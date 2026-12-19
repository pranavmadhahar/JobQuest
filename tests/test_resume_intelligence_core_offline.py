"""Offline tests for the isolated Level 1 Resume Intelligence analysis core.

No live LLM, external service, pipeline, database, Sheets, Gmail, or research
adapter calls are made. All inputs are synthetic and the model is injected.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import pytest
import yaml

from scripts import (
    gmail,
    jobquest_sheets,
    opportunity_repository,
    pipeline,
    postgres_ledger,
    research_verification_adapters,
)
from scripts import resume_intelligence_core as core


CANDIDATE: dict[str, Any] = {
    "schema_version": 1,
    "candidate": {
        "id": "synthetic-candidate-1",
        "name": "Synthetic Candidate",
        "resume": {
            "provider": "synthetic",
            "file_id": "resume.txt",
            "format": "txt",
        },
        "background": {
            "professional_history": [
                {
                    "organization": "Acme",
                    "role": "Data Analyst",
                    "start_date": "2020-01-01",
                    "end_date": "2024-06-30",
                    "responsibilities": ["Built weekly reports in SQL and Excel"],
                    "achievements": ["Reduced reporting effort by 8 hours per week"],
                }
            ],
            "career_gaps": [],
        },
        "technical_capabilities": {
            "skills": ["SQL", "Python", "Excel"],
            "projects": [
                {
                    "name": "Sales Dashboard",
                    "description": "Built a Python/SQL dashboard",
                    "contributions": ["Automated data refreshes"],
                }
            ],
            "certifications": [],
        },
        "supplementary_information": {
            "achievements": ["Presented findings to stakeholders"],
            "transferable_skills": ["Stakeholder communication"],
        },
        "career_interests": {
            "roles": ["Data Engineer"],
            "adjacent_specialisations": ["Analytics Engineering"],
        },
    },
}

RESUME = """RESUME

Professional Summary
Data analyst with over three years of experience turning business questions into clear reports.

Professional Experience
Acme Corp — Data Analyst (2020-2024)
- Built weekly reports in SQL and Excel.
- Reduced reporting effort by 8 hours per week.
- Presented findings to stakeholders.

Projects
Sales Dashboard
- Built a Python/SQL dashboard that automated data refreshes.

Education
Bachelor of Science in Statistics, Example University (2016-2020)

Limitations
No production Kubernetes experience.
"""

JOBS: list[dict[str, Any]] = [
    {
        "job_title": "Data Engineer",
        "company": "Acme",
        "source_type": "job_description",
        "requirements": [
            "Python",
            "SQL",
            "data pipelines",
            "cloud platforms",
            "Kubernetes",
            "Airflow",
        ],
    },
    {
        "job_title": "Data Engineer",
        "company": "Market",
        "source_type": "market_requirements",
        "requirements": ["Python", "SQL", "data modeling", "orchestration"],
    },
]


class _FakeModel:
    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = payload
        self.calls: list[tuple[str, str, str]] = []

    def complete(
        self,
        prompt: str,
        *,
        stage: str,
        purpose: str,
    ) -> Mapping[str, Any]:
        self.calls.append((stage, purpose, prompt))
        return {
            "content": json.dumps(self.payload),
            "model": "test-model",
            "usage": {},
            "cost": 0.0,
            "cost_known": True,
        }


def _payload(*recommendations: Mapping[str, Any], ats: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if ats is None:
        ats = {
            "schema_version": core.ATS_SCHEMA_VERSION,
            "target_roles_or_specialisations": ["Data Engineer"],
            "requirement_evidence_ids": [],
            "basis": "GENERAL_READABILITY_ONLY",
            "input_format": "PLAIN_TEXT",
            "parser_tested": False,
            "findings": [
                {
                    "finding_id": "ats-fmt-001",
                    "dimension": "FORMATTING_PARSING",
                    "finding_type": "NOT_ASSESSABLE",
                    "requirement_evidence_ids": [],
                    "resume_evidence_ids": [],
                    "claims": [],
                    "term_or_phrase": "",
                    "section": "",
                    "candidate_support": "NOT_APPLICABLE",
                    "candidate_confirmation_required": False,
                    "candidate_confirmation_question": "",
                    "confidence": "Low",
                    "uncertainty": "",
                    "established_vs_inference": "ESTABLISHED",
                    "related_recommendation_ids": [],
                }
            ],
        }
    return {
        "schema_version": core.SCHEMA_VERSION,
        "recommendations": list(recommendations),
        "ats": ats,
    }


def _run(
    payload: Mapping[str, Any],
    *,
    candidate: Mapping[str, Any] | None = None,
    resume_text: str | None = None,
    opportunities: list[dict[str, Any]] | None = None,
) -> core.AnalysisResult:
    return core.run_analysis(
        candidate=candidate or CANDIDATE,
        resume_text=resume_text if resume_text is not None else RESUME,
        opportunities=opportunities if opportunities is not None else JOBS,
        model=_FakeModel(payload),
    )


def _eid(
    evidence: list[core.EvidenceRecord],
    *,
    source_type: str | None = None,
    contains: str | None = None,
    classification: str | None = None,
) -> str:
    for record in evidence:
        if source_type is not None and record.source_type != source_type:
            continue
        if contains is not None and contains.lower() not in record.claim_or_capability.lower():
            continue
        if classification is not None and record.classification != classification:
            continue
        return record.evidence_id
    raise AssertionError("expected evidence record not found")


def _claim(claim_id: str, text: str, evidence_ids: list[str]) -> dict[str, Any]:
    return {
        "claim_id": claim_id,
        "text": text,
        "evidence_ids": evidence_ids,
    }


def _finding(
    finding_id: str,
    dimension: str,
    finding_type: str,
    *,
    requirement_evidence_ids: list[str] | None = None,
    resume_evidence_ids: list[str] | None = None,
    claims: list[dict[str, Any]] | None = None,
    term_or_phrase: str = "",
    section: str = "",
    candidate_support: str | None = None,
    candidate_confirmation_required: bool = False,
    candidate_confirmation_question: str = "",
    confidence: str = "High",
    uncertainty: str = "",
    established_vs_inference: str = "ESTABLISHED",
    related_recommendation_ids: list[str] | None = None,
) -> dict[str, Any]:
    if candidate_support is None:
        candidate_support = (
            "NOT_APPLICABLE"
            if dimension in {"STRUCTURE", "FORMATTING_PARSING"}
            else "EVIDENCE_INSUFFICIENT"
        )
    return {
        "finding_id": finding_id,
        "dimension": dimension,
        "finding_type": finding_type,
        "requirement_evidence_ids": requirement_evidence_ids or [],
        "resume_evidence_ids": resume_evidence_ids or [],
        "claims": claims or [],
        "term_or_phrase": term_or_phrase,
        "section": section,
        "candidate_support": candidate_support,
        "candidate_confirmation_required": candidate_confirmation_required,
        "candidate_confirmation_question": candidate_confirmation_question,
        "confidence": confidence,
        "uncertainty": uncertainty,
        "established_vs_inference": established_vs_inference,
        "related_recommendation_ids": related_recommendation_ids or [],
    }


def _ats(
    *findings: Mapping[str, Any],
    requirement_evidence_ids: list[str] | None = None,
    basis: str = "EVALUATED_JOBS",
    target_roles: list[str] | None = None,
) -> dict[str, Any]:
    findings_list = list(findings)
    if not any(finding["dimension"] == "FORMATTING_PARSING" for finding in findings_list):
        findings_list.insert(
            0,
            _finding(
                "ats-fmt-001",
                "FORMATTING_PARSING",
                "NOT_ASSESSABLE",
            ),
        )
    return {
        "schema_version": core.ATS_SCHEMA_VERSION,
        "target_roles_or_specialisations": target_roles or ["Data Engineer"],
        "requirement_evidence_ids": requirement_evidence_ids or [],
        "basis": basis,
        "input_format": "PLAIN_TEXT",
        "parser_tested": False,
        "findings": findings_list,
    }


def _recommendation(**overrides: Any) -> dict[str, Any]:
    recommendation: dict[str, Any] = {
        "recommendation_id": "ri-001",
        "category": "UNDERREPRESENTED_EXPERIENCE",
        "priority": "HIGH",
        "relevant_section": "Professional Summary",
        "evidence_ids": [],
        "issue_or_opportunity": "UNDERREPRESENTED_EVIDENCE",
        "claims": [],
        "suggested_wording": "",
        "target_roles_or_specialisations": ["Data Engineer"],
        "ats_market_relevance": "",
        "requirement_evidence_ids": [],
        "rationale": "EVIDENCE_DOCUMENTED",
        "confidence": "Medium",
        "uncertainty": "",
        "candidate_confirmation_question": "",
        "established_vs_inference": "ESTABLISHED",
        "candidate_confirmation_required": False,
        "gap_capability": "",
    }
    recommendation.update(overrides)
    return recommendation


def test_evidence_inventory_has_source_provenance_and_classifications() -> None:
    result = _run(_payload())

    assert len({record.evidence_id for record in result.evidence}) == len(result.evidence)
    assert any(
        record.source_type == "RESUME" and record.classification == "DIRECTLY_DOCUMENTED"
        for record in result.evidence
    )
    assert any(
        record.source_type == "CANDIDATE_PROFILE"
        and record.experience_context == "EMPLOYMENT"
        for record in result.evidence
    )
    assert any(
        record.source_type == "JOB_DESCRIPTION"
        and "Kubernetes" in record.claim_or_capability
        for record in result.evidence
    )
    assert any(
        record.source_type == "MARKET_REQUIREMENT"
        and "data modeling" in record.claim_or_capability
        for record in result.evidence
    )
    assert any(
        record.source_type == "RESUME"
        and record.claim_or_capability == "No production Kubernetes experience."
        and record.experience_context == "UNKNOWN"
        for record in result.evidence
    )

    uncertain_resume = (
        "RESUME\n\nLimitations\n- Approximately 8 hours per week of manual reporting.\n"
    )
    uncertain_result = _run(_payload(), resume_text=uncertain_resume)
    assert any(
        record.source_type == "RESUME"
        and record.classification == "AWAITING_CONFIRMATION"
        and record.candidate_confirmation_required
        for record in uncertain_result.evidence
    )


def test_all_four_categories_and_validation_rules() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    presented_resume = _eid(evidence, source_type="RESUME", contains="Presented findings")
    presented_profile = _eid(evidence, source_type="CANDIDATE_PROFILE", contains="Presented findings")
    airflow_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="Airflow")
    kubernetes_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="Kubernetes")
    kubernetes_limit = _eid(
        evidence,
        source_type="RESUME",
        contains="No production Kubernetes experience",
    )
    transferable_profile = _eid(
        evidence,
        source_type="CANDIDATE_PROFILE",
        contains="Stakeholder communication",
    )

    result = _run(
        _payload(
            _recommendation(
                recommendation_id="ri-001",
                category="UNDERREPRESENTED_EXPERIENCE",
                priority="HIGH",
                evidence_ids=[presented_resume, presented_profile],
                issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
                claims=[
                    _claim("c-001", "Presented findings to stakeholders", [presented_resume]),
                    _claim("c-002", "Presented findings to stakeholders", [presented_profile]),
                ],
                suggested_wording="Presented findings to stakeholders",
                rationale="EVIDENCE_DOCUMENTED",
            ),
            _recommendation(
                recommendation_id="ri-002",
                category="UNVERIFIED_MISSING_EVIDENCE",
                priority="MEDIUM",
                evidence_ids=[airflow_job],
                issue_or_opportunity="MISSING_EVIDENCE",
                claims=[_claim("c-003", "Requires: Airflow", [airflow_job])],
                suggested_wording="",
                target_roles_or_specialisations=["Data Engineer"],
                rationale="CANDIDATE_CONFIRMATION_REQUIRED",
                uncertainty="No candidate evidence was provided for Airflow.",
                candidate_confirmation_question="Do you have any experience with Airflow?",
                established_vs_inference="INFERRED",
                candidate_confirmation_required=True,
            ),
            _recommendation(
                recommendation_id="ri-003",
                category="TRANSFERABLE_STRENGTHS",
                priority="MEDIUM",
                evidence_ids=[presented_resume, transferable_profile],
                issue_or_opportunity="TRANSFERABLE_STRENGTH",
                claims=[
                    _claim("c-004", "Presented findings to stakeholders", [presented_resume]),
                    _claim("c-005", "Stakeholder communication", [transferable_profile]),
                ],
                suggested_wording="Presented findings to stakeholders",
                target_roles_or_specialisations=["Data Engineer", "Analytics Engineering"],
                rationale="EVIDENCE_DOCUMENTED",
            ),
            _recommendation(
                recommendation_id="ri-004",
                category="DEVELOPMENT_GAP",
                priority="DEVELOPMENT_OPPORTUNITY",
                evidence_ids=[kubernetes_job, kubernetes_limit],
                issue_or_opportunity="DEVELOPMENT_GAP",
                gap_capability="Kubernetes",
                claims=[
                    _claim("c-006", "Requires: Kubernetes", [kubernetes_job]),
                    _claim("c-007", "No production Kubernetes experience.", [kubernetes_limit]),
                ],
                suggested_wording="",
                requirement_evidence_ids=[kubernetes_job],
                rationale="MARKET_REQUIREMENT_AND_LIMITATION",
                uncertainty="Candidate confirmation is required; absence from production work does not by itself prove lack of exposure.",
                candidate_confirmation_question=(
                    "Can you confirm whether you have any production Kubernetes experience, "
                    "including training or lab work?"
                ),
                established_vs_inference="INFERRED",
                candidate_confirmation_required=True,
            ),
        )
    )

    assert [item.category for item in result.recommendations] == [
        "UNDERREPRESENTED_EXPERIENCE",
        "UNVERIFIED_MISSING_EVIDENCE",
        "TRANSFERABLE_STRENGTHS",
        "DEVELOPMENT_GAP",
    ]
    assert all(item.recommendation_id for item in result.recommendations)
    assert all(item.evidence_ids for item in result.recommendations)


def test_missing_evidence_is_not_classified_as_a_development_gap() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    airflow_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="Airflow")
    summary = _eid(evidence, source_type="RESUME", contains="Data analyst")

    with pytest.raises(core.AnalysisValidationError, match="candidate/resume/profile evidence"):
        _run(
            _payload(
                _recommendation(
                    recommendation_id="ri-gap",
                    category="DEVELOPMENT_GAP",
                    priority="DEVELOPMENT_OPPORTUNITY",
                    evidence_ids=[airflow_job],
                    issue_or_opportunity="DEVELOPMENT_GAP",
                    gap_capability="Airflow",
                    claims=[_claim("c-001", "Requires: Airflow", [airflow_job])],
                    suggested_wording="",
                    requirement_evidence_ids=[airflow_job],
                    rationale="MARKET_REQUIREMENT",
                    uncertainty="Candidate confirmation may be required.",
                    candidate_confirmation_question="Do you have Airflow experience?",
                    established_vs_inference="INFERRED",
                    candidate_confirmation_required=True,
                )
            )
        )

    with pytest.raises(core.AnalysisValidationError, match="capability-specific absence evidence"):
        _run(
            _payload(
                _recommendation(
                    recommendation_id="ri-gap",
                    category="DEVELOPMENT_GAP",
                    priority="DEVELOPMENT_OPPORTUNITY",
                    evidence_ids=[airflow_job, summary],
                    issue_or_opportunity="DEVELOPMENT_GAP",
                    gap_capability="Airflow",
                    claims=[_claim("c-001", "Requires: Airflow", [airflow_job])],
                    suggested_wording="",
                    requirement_evidence_ids=[airflow_job],
                    rationale="MARKET_REQUIREMENT",
                    uncertainty="Candidate confirmation may be required.",
                    candidate_confirmation_question="Do you have Airflow experience?",
                    established_vs_inference="INFERRED",
                    candidate_confirmation_required=True,
                )
            )
        )

    result = _run(
        _payload(
            _recommendation(
                recommendation_id="ri-missing",
                category="UNVERIFIED_MISSING_EVIDENCE",
                priority="MEDIUM",
                evidence_ids=[airflow_job],
                issue_or_opportunity="MISSING_EVIDENCE",
                claims=[_claim("c-001", "Requires: Airflow", [airflow_job])],
                suggested_wording="",
                rationale="CANDIDATE_CONFIRMATION_REQUIRED",
                uncertainty="No candidate evidence was provided.",
                candidate_confirmation_question="Do you have any Airflow experience?",
                established_vs_inference="INFERRED",
                candidate_confirmation_required=True,
            )
        )
    )
    assert result.recommendations[0].category == "UNVERIFIED_MISSING_EVIDENCE"


def test_unknown_evidence_reference_is_rejected() -> None:
    with pytest.raises(core.AnalysisValidationError, match="unknown evidence IDs"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=["does-not-exist"],
                    claims=[_claim("c-001", "Any text", ["does-not-exist"])],
                )
            )
        )


def test_invalid_category_schema_and_unknown_keys_are_rejected() -> None:
    with pytest.raises(core.AnalysisValidationError, match="invalid category"):
        _run(
            _payload(
                _recommendation(
                    category="UNRELATED_FIELD",
                    claims=[_claim("c-001", "Any text", ["does-not-exist"])],
                )
            )
        )

    incomplete = _recommendation()
    del incomplete["rationale"]
    with pytest.raises(core.AnalysisValidationError, match="missing keys"):
        _run(_payload(incomplete))

    with pytest.raises(core.AnalysisValidationError, match="unknown keys"):
        _run(
            _payload(
                _recommendation(
                    ats_score=0,
                )
            )
        )


def test_empty_recommendation_output_is_accepted() -> None:
    result = _run(_payload())
    assert result.recommendations == []


def test_unrelated_field_target_is_rejected() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")

    with pytest.raises(core.AnalysisValidationError, match="unrelated field"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[presented],
                    claims=[_claim("c-001", "Presented findings to stakeholders", [presented])],
                    target_roles_or_specialisations=["Product Management"],
                )
            )
        )


def test_no_invented_dates_metrics_achievements_or_ats_keywords() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    reporting = _eid(
        evidence,
        source_type="RESUME",
        contains="Reduced reporting effort by 8 hours",
    )
    kubernetes_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="Kubernetes")
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")

    with pytest.raises(core.AnalysisValidationError, match="verbatim quote"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[reporting],
                    claims=[_claim("c-001", "Reduced reporting effort by 8 hours per week.", [reporting])],
                    suggested_wording="In 2030, increased revenue by 50%.",
                )
            )
        )

    with pytest.raises(core.AnalysisValidationError, match="verbatim quote"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[reporting],
                    claims=[_claim("c-001", "Reduced reporting effort by 8 hours per week.", [reporting])],
                    suggested_wording="Increased revenue substantially.",
                )
            )
        )

    with pytest.raises(core.AnalysisValidationError, match="ATS/market keyword"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[presented, kubernetes_job],
                    claims=[
                        _claim("c-001", "Presented findings to stakeholders", [presented]),
                        _claim("c-002", "Requires: Kubernetes", [kubernetes_job]),
                    ],
                    requirement_evidence_ids=[kubernetes_job],
                    ats_market_relevance="Kubernetess",
                )
            )
        )


def test_conflicting_sources_require_uncertainty_and_confirmation() -> None:
    conflicting_candidate = copy.deepcopy(CANDIDATE)
    conflicting_candidate["candidate"]["background"]["professional_history"][0][
        "achievements"
    ] = ["Reduced reporting effort by 5 hours per week"]

    evidence = core.build_evidence(
        conflicting_candidate,
        RESUME,
        JOBS,
    )
    reporting_resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Reduced reporting effort by 8 hours",
    )
    reporting_profile = _eid(
        evidence,
        source_type="CANDIDATE_PROFILE",
        contains="Reduced reporting effort by 5 hours",
    )

    with pytest.raises(core.AnalysisValidationError, match="conflicting sources"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[reporting_resume, reporting_profile],
                    claims=[
                        _claim("c-001", "Reduced reporting effort by 8 hours per week.", [reporting_resume]),
                        _claim("c-002", "Reduced reporting effort by 5 hours per week", [reporting_profile]),
                    ],
                    established_vs_inference="ESTABLISHED",
                )
            ),
            candidate=conflicting_candidate,
        )

    result = _run(
        _payload(
            _recommendation(
                evidence_ids=[reporting_resume, reporting_profile],
                issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
                claims=[
                    _claim("c-001", "Reduced reporting effort by 8 hours per week.", [reporting_resume]),
                    _claim("c-002", "Reduced reporting effort by 5 hours per week", [reporting_profile]),
                ],
                suggested_wording="",
                rationale="EVIDENCE_DOCUMENTED",
                uncertainty="Sources differ: 8 hours per week in the resume and 5 hours per week in the profile.",
                candidate_confirmation_question="Which reporting-effort reduction is accurate?",
                established_vs_inference="MIXED",
                candidate_confirmation_required=True,
            )
        ),
        candidate=conflicting_candidate,
    )
    assert result.recommendations[0].category == "UNDERREPRESENTED_EXPERIENCE"
    assert result.recommendations[0].uncertainty
    assert result.warnings


def test_fabricated_issue_or_rationale_narrative_is_rejected() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")

    with pytest.raises(core.AnalysisValidationError, match="controlled issue type"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[presented],
                    issue_or_opportunity=(
                        "Candidate has 20 years of enterprise leadership "
                        "and a Nobel Prize."
                    ),
                    rationale=(
                        "Candidate won a Nobel Prize and led enterprise transformation."
                    ),
                    claims=[_claim("c-001", "Presented findings to stakeholders", [presented])],
                )
            )
        )


def test_fabricated_claim_record_is_rejected() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")

    with pytest.raises(core.AnalysisValidationError, match="verbatim quote"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[presented],
                    issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
                    rationale="EVIDENCE_DOCUMENTED",
                    claims=[
                        _claim(
                            "c-001",
                            "Candidate has 20 years of enterprise leadership and a Nobel Prize.",
                            [presented],
                        )
                    ],
                )
            )
        )


def test_kubernetes_gap_requires_capability_specific_absence() -> None:
    hobby_resume = "RESUME\n\nHobbies\nNo other hobbies.\n"
    evidence = core.build_evidence(CANDIDATE, hobby_resume, JOBS)
    kubernetes_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="Kubernetes")
    hobbies = _eid(evidence, source_type="RESUME", contains="No other hobbies")

    with pytest.raises(
        core.AnalysisValidationError, match="capability-specific absence evidence"
    ):
        _run(
            _payload(
                _recommendation(
                    recommendation_id="ri-gap",
                    category="DEVELOPMENT_GAP",
                    priority="DEVELOPMENT_OPPORTUNITY",
                    evidence_ids=[kubernetes_job, hobbies],
                    issue_or_opportunity="DEVELOPMENT_GAP",
                    gap_capability="Kubernetes",
                    claims=[
                        _claim("c-001", "Requires: Kubernetes", [kubernetes_job]),
                        _claim("c-002", "No other hobbies.", [hobbies]),
                    ],
                    suggested_wording="",
                    requirement_evidence_ids=[kubernetes_job],
                    rationale="MARKET_REQUIREMENT_AND_LIMITATION",
                    uncertainty="Candidate confirmation is required.",
                    candidate_confirmation_question="Do you have any Kubernetes experience?",
                    established_vs_inference="INFERRED",
                    candidate_confirmation_required=True,
                )
            ),
            resume_text=hobby_resume,
        )


def test_positive_training_is_not_treated_as_absence() -> None:
    training_resume = "RESUME\n\nProfessional Experience\n- Completed Kubernetes training.\n"
    evidence = core.build_evidence(CANDIDATE, training_resume, JOBS)
    kubernetes_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="Kubernetes")
    training = _eid(evidence, source_type="RESUME", contains="Completed Kubernetes training")

    with pytest.raises(
        core.AnalysisValidationError, match="capability-specific absence evidence"
    ):
        _run(
            _payload(
                _recommendation(
                    recommendation_id="ri-gap",
                    category="DEVELOPMENT_GAP",
                    priority="DEVELOPMENT_OPPORTUNITY",
                    evidence_ids=[kubernetes_job, training],
                    issue_or_opportunity="DEVELOPMENT_GAP",
                    gap_capability="Kubernetes",
                    claims=[
                        _claim("c-001", "Requires: Kubernetes", [kubernetes_job]),
                        _claim("c-002", "Completed Kubernetes training.", [training]),
                    ],
                    suggested_wording="",
                    requirement_evidence_ids=[kubernetes_job],
                    rationale="MARKET_REQUIREMENT_AND_LIMITATION",
                    uncertainty="Candidate confirmation is required.",
                    candidate_confirmation_question="Do you have any Kubernetes experience?",
                    established_vs_inference="INFERRED",
                    candidate_confirmation_required=True,
                )
            ),
            resume_text=training_resume,
        )


def test_rephrased_stronger_achievement_in_suggested_wording_is_rejected() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    reporting = _eid(
        evidence,
        source_type="RESUME",
        contains="Reduced reporting effort by 8 hours",
    )

    with pytest.raises(core.AnalysisValidationError, match="verbatim quote"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[reporting],
                    claims=[
                        _claim(
                            "c-001",
                            "Reduced reporting effort by 8 hours per week.",
                            [reporting],
                        )
                    ],
                    suggested_wording="Expertly transformed enterprise data workflows.",
                )
            )
        )


def test_suggested_wording_cannot_combine_date_and_metric_across_records() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    reporting = _eid(
        evidence,
        source_type="RESUME",
        contains="Reduced reporting effort by 8 hours",
    )
    employment = _eid(evidence, source_type="RESUME", contains="2020-2024")

    with pytest.raises(core.AnalysisValidationError, match="verbatim quote"):
        _run(
            _payload(
                _recommendation(
                    evidence_ids=[reporting, employment],
                    claims=[
                        _claim(
                            "c-001",
                            "Reduced reporting effort by 8 hours per week.",
                            [reporting],
                        ),
                        _claim(
                            "c-002",
                            "Acme Corp — Data Analyst (2020-2024)",
                            [employment],
                        ),
                    ],
                    suggested_wording=(
                        "In 2024, reduced reporting effort by 8 hours per week."
                    ),
                )
            )
        )


def test_ats_keyword_alignment_requires_candidate_evidence_containing_the_term() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    airflow_requirement = _eid(
        evidence,
        source_type="JOB_DESCRIPTION",
        contains="Airflow",
    )
    sql_resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    sql_text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == sql_resume
    )
    requirement = _finding(
        "ats-kw-001",
        "KEYWORD_TERMINOLOGY",
        "ALIGNED",
        requirement_evidence_ids=[airflow_requirement],
        resume_evidence_ids=[sql_resume],
        claims=[_claim("ats-c1", sql_text, [sql_resume])],
        term_or_phrase="Airflow",
        candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        established_vs_inference="ESTABLISHED",
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="candidate evidence does not contain the term",
    ):
        _run(_payload(ats=_ats(requirement)))

    requirement_only = _finding(
        "ats-kw-002",
        "KEYWORD_TERMINOLOGY",
        "ALIGNED",
        requirement_evidence_ids=[airflow_requirement],
        resume_evidence_ids=[],
        claims=[_claim("ats-c2", "Airflow", [airflow_requirement])],
        term_or_phrase="Airflow",
        candidate_support="EVIDENCE_INSUFFICIENT",
        candidate_confirmation_required=True,
        candidate_confirmation_question=(
            "Does the candidate have any Airflow experience not mentioned in the resume?"
        ),
        established_vs_inference="INFERRED",
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="claim must cite candidate resume evidence",
    ):
        _run(_payload(ats=_ats(requirement_only)))


def test_ats_keyword_missing_evidence_is_insufficient_not_a_gap() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    airflow_requirement = _eid(
        evidence,
        source_type="JOB_DESCRIPTION",
        contains="Airflow",
    )
    finding = _finding(
        "ats-kw-003",
        "KEYWORD_TERMINOLOGY",
        "EVIDENCE_INSUFFICIENT",
        requirement_evidence_ids=[airflow_requirement],
        resume_evidence_ids=[],
        claims=[],
        term_or_phrase="Airflow",
        candidate_support="EVIDENCE_INSUFFICIENT",
        candidate_confirmation_required=True,
        candidate_confirmation_question=(
            "Does the candidate have any Airflow experience not mentioned in the resume?"
        ),
        established_vs_inference="INFERRED",
    )
    result = _run(_payload(ats=_ats(finding)))
    assert result.ats_assessment is not None
    keyword = next(
        finding
        for finding in result.ats_assessment.findings
        if finding.dimension == "KEYWORD_TERMINOLOGY"
    )
    assert keyword.finding_type == "EVIDENCE_INSUFFICIENT"
    assert keyword.resume_evidence_ids == []
    assert keyword.candidate_support == "EVIDENCE_INSUFFICIENT"
    assert keyword.candidate_confirmation_required is True
    assert keyword.candidate_confirmation_question


def test_ats_terminology_gap_requires_candidate_capability_evidence_and_confirmation() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    requirement = _eid(
        evidence,
        source_type="JOB_DESCRIPTION",
        contains="data pipelines",
    )
    resume = _eid(
        evidence,
        source_type="RESUME",
        contains="automated data refreshes",
    )
    text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == resume
    )
    finding = _finding(
        "ats-kw-004",
        "KEYWORD_TERMINOLOGY",
        "TERMINOLOGY_GAP",
        requirement_evidence_ids=[requirement],
        resume_evidence_ids=[resume],
        claims=[_claim("ats-c3", text, [resume])],
        term_or_phrase="data pipelines",
        candidate_support="SUPPORTED_PROJECT_ONLY",
        candidate_confirmation_required=True,
        candidate_confirmation_question=(
            "Does the candidate have hands-on experience with data pipelines or "
            "orchestration tools such as Airflow?"
        ),
        established_vs_inference="INFERRED",
    )
    result = _run(_payload(ats=_ats(finding)))
    assert result.ats_assessment is not None
    keyword = next(
        finding
        for finding in result.ats_assessment.findings
        if finding.dimension == "KEYWORD_TERMINOLOGY"
    )
    assert keyword.finding_type == "TERMINOLOGY_GAP"
    assert keyword.term_or_phrase == "data pipelines"
    assert keyword.candidate_support == "SUPPORTED_PROJECT_ONLY"
    assert keyword.candidate_confirmation_required is True
    assert keyword.claims[0].text == text

    sql_requirement = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    sql_resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    sql_text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == sql_resume
    )
    wrong_gap = _finding(
        "ats-kw-005",
        "KEYWORD_TERMINOLOGY",
        "TERMINOLOGY_GAP",
        requirement_evidence_ids=[sql_requirement],
        resume_evidence_ids=[sql_resume],
        claims=[_claim("ats-c4", sql_text, [sql_resume])],
        term_or_phrase="SQL",
        candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        candidate_confirmation_required=True,
        candidate_confirmation_question=(
            "Does the candidate have SQL experience not mentioned in the resume?"
        ),
        established_vs_inference="INFERRED",
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="must not be a terminology gap",
    ):
        _run(_payload(ats=_ats(wrong_gap)))


def test_ats_candidate_support_classification_distinguishes_contexts() -> None:
    support_resume = """RESUME

Professional Summary
Data analyst with SQL reporting experience.

Professional Experience
Acme Corp — Data Analyst (2020-2024)
- Built weekly SQL reports.

Projects
Sales Dashboard
- Built a Python/SQL dashboard.

Certifications
SQL for Data Analysis (2023)
"""
    evidence = core.build_evidence(CANDIDATE, support_resume, JOBS)
    requirement = _eid(
        evidence,
        source_type="JOB_DESCRIPTION",
        contains="SQL",
    )
    cases = [
        ("SUPPORTED_DIRECT_EMPLOYMENT", "Built weekly SQL reports."),
        ("SUPPORTED_PROJECT_ONLY", "Built a Python/SQL dashboard."),
        ("SUPPORTED_TRAINING_ONLY", "SQL for Data Analysis"),
        ("PARTIAL_CONTEXT_LIMIT", "Data analyst with SQL reporting experience."),
    ]
    for expected_support, phrase in cases:
        resume = _eid(evidence, source_type="RESUME", contains=phrase)
        text = next(
            record.claim_or_capability
            for record in evidence
            if record.evidence_id == resume
        )
        finding = _finding(
            "ats-support-001",
            "KEYWORD_TERMINOLOGY",
            "ALIGNED",
            requirement_evidence_ids=[requirement],
            resume_evidence_ids=[resume],
            claims=[_claim("ats-c1", text, [resume])],
            term_or_phrase="SQL",
            candidate_support=expected_support,
            established_vs_inference="ESTABLISHED",
        )
        result = _run(
            _payload(ats=_ats(finding)),
            resume_text=support_resume,
        )
        assert result.ats_assessment is not None
        keyword = next(
            finding
            for finding in result.ats_assessment.findings
            if finding.dimension == "KEYWORD_TERMINOLOGY"
        )
        assert keyword.candidate_support == expected_support

    airflow_requirement = _eid(
        evidence,
        source_type="JOB_DESCRIPTION",
        contains="Airflow",
    )
    insufficient = _finding(
        "ats-support-002",
        "KEYWORD_TERMINOLOGY",
        "EVIDENCE_INSUFFICIENT",
        requirement_evidence_ids=[airflow_requirement],
        resume_evidence_ids=[],
        claims=[],
        term_or_phrase="Airflow",
        candidate_support="EVIDENCE_INSUFFICIENT",
        candidate_confirmation_required=True,
        candidate_confirmation_question=(
            "Does the candidate have any Airflow experience not mentioned in the resume?"
        ),
        established_vs_inference="INFERRED",
    )
    result = _run(_payload(ats=_ats(insufficient)))
    assert result.ats_assessment is not None
    keyword = next(
        finding
        for finding in result.ats_assessment.findings
        if finding.dimension == "KEYWORD_TERMINOLOGY"
    )
    assert keyword.candidate_support == "EVIDENCE_INSUFFICIENT"


def test_ats_responsibilities_clarity_uses_resume_evidence() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == resume
    )
    finding = _finding(
        "ats-resp-001",
        "RESPONSIBILITIES_ACHIEVEMENTS",
        "CLEAR",
        resume_evidence_ids=[resume],
        claims=[_claim("ats-c1", text, [resume])],
        candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        established_vs_inference="ESTABLISHED",
    )
    result = _run(_payload(ats=_ats(finding)))
    assert result.ats_assessment is not None
    responsibilities = next(
        finding
        for finding in result.ats_assessment.findings
        if finding.dimension == "RESPONSIBILITIES_ACHIEVEMENTS"
    )
    assert responsibilities.finding_type == "CLEAR"
    assert responsibilities.candidate_support == "SUPPORTED_DIRECT_EMPLOYMENT"
    assert responsibilities.established_vs_inference == "ESTABLISHED"


def test_ats_structure_uses_observed_heading_only() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    heading = next(
        record
        for record in evidence
        if record.source_type == "RESUME"
        and record.is_heading
        and record.claim_or_capability == "Professional Experience"
    )
    finding = _finding(
        "ats-struct-001",
        "STRUCTURE",
        "CONSISTENT",
        resume_evidence_ids=[heading.evidence_id],
        claims=[_claim("ats-c1", "Professional Experience", [heading.evidence_id])],
        section="Professional Experience",
        candidate_support="NOT_APPLICABLE",
        established_vs_inference="ESTABLISHED",
    )
    result = _run(_payload(ats=_ats(finding)))
    assert result.ats_assessment is not None
    structure = next(
        finding
        for finding in result.ats_assessment.findings
        if finding.dimension == "STRUCTURE"
    )
    assert structure.finding_type == "CONSISTENT"
    assert structure.section == "Professional Experience"
    assert structure.candidate_support == "NOT_APPLICABLE"


def test_ats_structure_rejects_unobserved_section() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    heading = next(
        record
        for record in evidence
        if record.source_type == "RESUME"
        and record.is_heading
        and record.claim_or_capability == "Professional Experience"
    )
    finding = _finding(
        "ats-struct-002",
        "STRUCTURE",
        "CONSISTENT",
        resume_evidence_ids=[heading.evidence_id],
        claims=[_claim("ats-c1", "Professional Experience", [heading.evidence_id])],
        section="Experience",
        candidate_support="NOT_APPLICABLE",
        established_vs_inference="ESTABLISHED",
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="section is not an observed heading",
    ):
        _run(_payload(ats=_ats(finding)))


def test_ats_formatting_rejects_evidence_claims_or_links() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    resume = _eid(evidence, source_type="RESUME", contains="Built weekly reports")
    text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == resume
    )
    finding = _finding(
        "ats-fmt-003",
        "FORMATTING_PARSING",
        "NOT_ASSESSABLE",
        resume_evidence_ids=[resume],
        claims=[_claim("ats-c1", text, [resume])],
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="must not include factual claims",
    ):
        _run(_payload(ats=_ats(finding)))


def test_ats_responsibilities_rejects_job_language_claim() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    sql_resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    sql_requirement = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    finding = _finding(
        "ats-resp-002",
        "RESPONSIBILITIES_ACHIEVEMENTS",
        "CLEAR",
        requirement_evidence_ids=[sql_requirement],
        resume_evidence_ids=[sql_resume],
        claims=[_claim("ats-c1", "Requires: SQL", [sql_requirement])],
        candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        established_vs_inference="ESTABLISHED",
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="claim must cite candidate resume evidence",
    ):
        _run(_payload(ats=_ats(finding)))


def test_ats_formatting_is_not_assessable_for_plain_text() -> None:
    result = _run(
        _payload(
            ats=_ats(
                _finding(
                    "ats-fmt-002",
                    "FORMATTING_PARSING",
                    "NOT_ASSESSABLE",
                )
            )
        )
    )
    assert result.ats_assessment is not None
    assert result.ats_assessment.input_format == "PLAIN_TEXT"
    assert result.ats_assessment.parser_tested is False
    formatting = next(
        finding
        for finding in result.ats_assessment.findings
        if finding.dimension == "FORMATTING_PARSING"
    )
    assert formatting.finding_type == "NOT_ASSESSABLE"
    assert formatting.claims == []
    assert formatting.resume_evidence_ids == []
    assert formatting.requirement_evidence_ids == []
    assert formatting.candidate_support == "NOT_APPLICABLE"


def test_ats_claim_must_be_verbatim_from_cited_evidence() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    requirement = _eid(
        evidence,
        source_type="JOB_DESCRIPTION",
        contains="SQL",
    )
    resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    finding = _finding(
        "ats-kw-005",
        "KEYWORD_TERMINOLOGY",
        "ALIGNED",
        requirement_evidence_ids=[requirement],
        resume_evidence_ids=[resume],
        claims=[
            _claim(
                "ats-c1",
                "Expertly transformed enterprise data workflows",
                [resume],
            )
        ],
        term_or_phrase="SQL",
        candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        established_vs_inference="ESTABLISHED",
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="verbatim quote",
    ):
        _run(_payload(ats=_ats(finding)))


def test_ats_aligned_claim_must_mention_the_term() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    sql_requirement = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    sql_resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")
    finding = _finding(
        "ats-kw-006",
        "KEYWORD_TERMINOLOGY",
        "ALIGNED",
        requirement_evidence_ids=[sql_requirement],
        resume_evidence_ids=[sql_resume, presented],
        claims=[_claim("ats-c1", "Presented findings to stakeholders", [presented])],
        term_or_phrase="SQL",
        candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        established_vs_inference="ESTABLISHED",
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="a claim must contain the term",
    ):
        _run(_payload(ats=_ats(finding)))


def test_ats_aligned_claim_cannot_use_job_language_even_if_term_appears_elsewhere() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    sql_requirement = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    sql_resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")
    finding = _finding(
        "ats-kw-007",
        "KEYWORD_TERMINOLOGY",
        "ALIGNED",
        requirement_evidence_ids=[sql_requirement],
        resume_evidence_ids=[sql_resume, presented],
        # The quoted claim comes from the job description and contains SQL, but
        # it is not candidate evidence. A candidate record also contains SQL,
        # so a weak implementation could otherwise accept this as ALIGNED.
        claims=[_claim("ats-c1", "Requires: SQL", [sql_requirement])],
        term_or_phrase="SQL",
        candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        established_vs_inference="ESTABLISHED",
    )
    with pytest.raises(
        core.AnalysisValidationError,
        match="claim must cite candidate resume evidence",
    ):
        _run(_payload(ats=_ats(finding)))


def test_ats_plain_text_requires_formatting_not_assessable() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    sql_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    sql_resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    sql_text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == sql_resume
    )
    ats = {
        "schema_version": core.ATS_SCHEMA_VERSION,
        "target_roles_or_specialisations": ["Data Engineer"],
        "requirement_evidence_ids": [sql_job],
        "basis": "EVALUATED_JOBS",
        "input_format": "PLAIN_TEXT",
        "parser_tested": False,
        "findings": [
            _finding(
                "ats-kw-001",
                "KEYWORD_TERMINOLOGY",
                "ALIGNED",
                requirement_evidence_ids=[sql_job],
                resume_evidence_ids=[sql_resume],
                claims=[_claim("ats-c1", sql_text, [sql_resume])],
                term_or_phrase="SQL",
                candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
                established_vs_inference="ESTABLISHED",
            )
        ],
    }
    with pytest.raises(
        core.AnalysisValidationError,
        match="FORMATTING_PARSING NOT_ASSESSABLE",
    ):
        _run(_payload(ats=ats))


def test_ats_is_cross_cutting_and_links_to_existing_recommendation() -> None:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    sql_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    sql_resume = _eid(
        evidence,
        source_type="RESUME",
        contains="Built weekly reports in SQL and Excel",
    )
    sql_text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == sql_resume
    )
    heading = next(
        record
        for record in evidence
        if record.source_type == "RESUME"
        and record.is_heading
        and record.claim_or_capability == "Professional Experience"
    )
    recommendation = _recommendation(
        recommendation_id="ri-001",
        category="UNDERREPRESENTED_EXPERIENCE",
        priority="MEDIUM",
        relevant_section="Professional Experience",
        evidence_ids=[sql_resume],
        issue_or_opportunity="UNDERREPRESENTED_EVIDENCE",
        claims=[_claim("rec-c1", sql_text, [sql_resume])],
        suggested_wording=sql_text,
        rationale="EVIDENCE_DOCUMENTED",
    )
    ats = _ats(
        _finding(
            "ats-kw-001",
            "KEYWORD_TERMINOLOGY",
            "ALIGNED",
            requirement_evidence_ids=[sql_job],
            resume_evidence_ids=[sql_resume],
            claims=[_claim("ats-c1", sql_text, [sql_resume])],
            term_or_phrase="SQL",
            candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
            established_vs_inference="ESTABLISHED",
            related_recommendation_ids=["ri-001"],
        ),
        _finding(
            "ats-resp-001",
            "RESPONSIBILITIES_ACHIEVEMENTS",
            "CLEAR",
            resume_evidence_ids=[sql_resume],
            claims=[_claim("ats-c2", sql_text, [sql_resume])],
            candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
            established_vs_inference="ESTABLISHED",
            related_recommendation_ids=["ri-001"],
        ),
        _finding(
            "ats-struct-001",
            "STRUCTURE",
            "CONSISTENT",
            resume_evidence_ids=[heading.evidence_id],
            claims=[_claim("ats-c3", "Professional Experience", [heading.evidence_id])],
            section="Professional Experience",
            candidate_support="NOT_APPLICABLE",
            established_vs_inference="ESTABLISHED",
        ),
        _finding(
            "ats-fmt-002",
            "FORMATTING_PARSING",
            "NOT_ASSESSABLE",
        ),
    )
    result = _run(_payload(recommendation, ats=ats))

    assert len(result.recommendations) == 1
    assert result.recommendations[0].category == "UNDERREPRESENTED_EXPERIENCE"
    assert result.ats_assessment is not None
    dimensions = {finding.dimension for finding in result.ats_assessment.findings}
    assert dimensions == {
        "KEYWORD_TERMINOLOGY",
        "RESPONSIBILITIES_ACHIEVEMENTS",
        "STRUCTURE",
        "FORMATTING_PARSING",
    }
    linked = [
        finding
        for finding in result.ats_assessment.findings
        if "ri-001" in finding.related_recommendation_ids
    ]
    assert len(linked) == 2
    formatting = next(
        finding
        for finding in result.ats_assessment.findings
        if finding.dimension == "FORMATTING_PARSING"
    )
    assert formatting.related_recommendation_ids == []


def test_source_files_unchanged_and_cli_writes_only_explicit_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_path = tmp_path / "candidate.yaml"
    resume_path = tmp_path / "resume.txt"
    opportunities_path = tmp_path / "opportunities.json"
    output_path = tmp_path / "output.json"

    candidate_path.write_text(yaml.safe_dump(CANDIDATE), encoding="utf-8")
    resume_path.write_text(RESUME, encoding="utf-8")
    opportunities_path.write_text(json.dumps(JOBS), encoding="utf-8")

    def hashes() -> dict[str, str]:
        return {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (candidate_path, resume_path, opportunities_path)
        }

    before = hashes()
    real_result = core.run_analysis(
        candidate=yaml.safe_load(candidate_path.read_text(encoding="utf-8")),
        resume_text=resume_path.read_text(encoding="utf-8"),
        opportunities=json.loads(opportunities_path.read_text(encoding="utf-8")),
        model=_FakeModel(_payload()),
    )
    assert real_result.recommendations == []
    assert hashes() == before

    empty_result = core.AnalysisResult(
        schema_version=core.SCHEMA_VERSION,
        level=core.LEVEL,
        candidate_id="synthetic-candidate-1",
        resume_reference="resume.txt",
        evidence=core.build_evidence(CANDIDATE, RESUME, JOBS),
        recommendations=[],
        warnings=[],
    )
    monkeypatch.setattr(core, "run_analysis", lambda **kwargs: empty_result)

    exit_code = core.main(
        [
            "--candidate",
            str(candidate_path),
            "--resume",
            str(resume_path),
            "--opportunities",
            str(opportunities_path),
            "--out",
            str(output_path),
        ]
    )

    assert exit_code == 0
    assert hashes() == before
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert "analysis" in payload
    assert "summary" in payload
    assert payload["analysis"]["recommendations"] == []


def test_no_pipeline_external_or_persistence_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("forbidden integration called")

    monkeypatch.setattr(pipeline, "run_pipeline", forbidden)
    monkeypatch.setattr(jobquest_sheets, "build_tracker_row_v2", forbidden)
    monkeypatch.setattr(gmail, "send_gmail_report", forbidden)
    monkeypatch.setattr(
        postgres_ledger,
        "PostgresLLMCallLedger",
        forbidden,
    )
    monkeypatch.setattr(
        opportunity_repository,
        "PostgresOpportunityRepository",
        forbidden,
    )
    monkeypatch.setattr(
        research_verification_adapters,
        "build_research_adapter",
        forbidden,
    )
    monkeypatch.setattr(
        research_verification_adapters,
        "build_url_verification_adapter",
        forbidden,
    )

    result = _run(_payload())
    assert result.recommendations == []


def test_model_invocation_uses_existing_contract() -> None:
    model = _FakeModel(_payload())
    core.run_analysis(
        candidate=CANDIDATE,
        resume_text=RESUME,
        opportunities=JOBS,
        model=model,
    )

    assert len(model.calls) == 1
    stage, purpose, prompt = model.calls[0]
    assert stage == "RESUME_INTELLIGENCE_LEVEL_1"
    assert purpose == "analysis"
    assert core.SCHEMA_VERSION in prompt
    assert "UNDERREPRESENTED_EXPERIENCE" in prompt
    assert "Data Engineer" in prompt
    assert "KEYWORD_TERMINOLOGY" in prompt
    assert "FORMATTING_PARSING" in prompt
    assert "candidate_support" in prompt

def test_build_and_submit_resume_result_round_trip() -> None:
    request = core.build_resume_request(
        candidate=CANDIDATE,
        resume_text=RESUME,
        opportunities=JOBS,
    )
    assert request["schema_version"] == "resume.request.v1"
    assert request["level"] == core.LEVEL
    assert request["candidate_id"] == "synthetic-candidate-1"
    assert request["input_format"] == "PLAIN_TEXT"
    assert request["prompt"]
    assert request["evidence"]

    result = core.submit_resume_result(
        request,
        {"content": json.dumps(_payload())},
    )
    direct = core.run_analysis(
        candidate=CANDIDATE,
        resume_text=RESUME,
        opportunities=JOBS,
        model=_FakeModel(_payload()),
    )
    assert result.to_dict() == direct.to_dict()


def test_submit_rejects_incompletion_or_request_mismatch() -> None:
    request = core.build_resume_request(
        candidate=CANDIDATE,
        resume_text=RESUME,
        opportunities=JOBS,
    )
    with pytest.raises(core.AnalysisValidationError):
        core.submit_resume_result(request, {"content": "not json"})
    with pytest.raises(core.AnalysisValidationError):
        core.submit_resume_result(
            request,
            {
                "content": json.dumps(
                    _payload(
                        ats={
                            **_payload()["ats"],
                            "input_format": "DOCX",
                        }
                    )
                )
            },
        )
