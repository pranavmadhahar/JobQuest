"""Focused tests for Career Decision Support evidence reporting."""

from __future__ import annotations

import pytest

from scripts import career_decision_support, jobquest_cli


_OPPORTUNITY_IDS = [
    "opp_2c184959169f4c6ab4cd",
    "opp_4093683c9c0c49dbb9ee",
    "opp_4926754554824ec083cb",
    "opp_8e8bea8f231e4274a769",
    "opp_d73698c06be14e9db32c",
]


def _candidate_profile() -> dict:
    return {
        "projects": [
            {
                "name": "QuestAI",
                "years": "2026",
                "stack": "React, TypeScript, Node.js, Python, FastAPI, PostgreSQL",
                "note": "project-based; not professional software-development employment",
            }
        ],
        "certifications": ["IBM Full-Stack Software Developer Professional Certificate"],
        "technical_skills": ["React", "TypeScript", "Node.js", "Python", "PostgreSQL"],
        "additional_context": (
            "The MERN text in the skills line is ambiguous. No Java/Spring Boot/"
            "Next.js/security evidence is present."
        ),
        "professional_history": [
            {
                "roles": "Launch Manager; Expansion Manager",
                "years": "2017-2019",
                "organization": "Example Organization A",
            },
            {
                "role": "Zonal Manager (Supply)",
                "years": "2015-2016",
                "organization": "Example Organization B",
            },
        ],
    }


def _requirement(requirement: str, result: str, evidence: str) -> dict:
    return {
        "result": result,
        "requirement": requirement,
        "classification": "explicit where stated",
        "candidate_evidence": evidence,
    }


def _employer_link(research_id: int, source_url: str) -> dict:
    return {
        "employer_id": research_id,
        "name": "Example Employer",
        "entity_type": "Direct employer",
        "website": "https://example.com",
        "role": "Example role",
        "is_primary": True,
        "attribution_record_id": str(research_id),
        "research_id": research_id,
        "research_trigger": "employer_intelligence",
        "research_status": "completed",
        "summary": "Example employer and role evidence.",
        "role_information": "Example role, exact requisition.",
        "job_description_available": True,
        "limitations": ["No application or close-date verification."],
        "source_urls": [source_url],
        "source_details": [],
        "sources": [{"url": source_url, "title": "Example source"}],
        "research_metadata": {
            "scope": "Example scope",
            "method": "official page",
            "role_match": "Exact title/location/technology confirmed.",
            "accessed_at": "2026-12-22",
            "limitations": ["No application or close-date verification."],
            "prepared_at": "2026-12-22T00:00:00+00:00",
            "source_urls": [source_url],
            "uncertainty": "No application/close-date verification.",
            "source_count": 1,
        },
        "role_match": "Exact title/location/technology confirmed.",
        "method": "official page",
        "accessed_at": "2026-12-22",
        "uncertainty": "No application/close-date verification.",
        "prepared_at": "2026-12-22T00:00:00+00:00",
        "source_count": 1,
        "employer_flexibility_evidence": "Unclear",
        "experience_alternatives_evidence": "Unclear",
        "contrary": False,
        "started_at": None,
        "completed_at": None,
        "error": None,
        "employer_evidence": {},
    }


def _opportunity(
    index: int,
    *,
    assessment_outcome: str = "INSUFFICIENT_INFORMATION",
    decision_outcome: str = "DEFER",
    employer_link: dict | None = None,
) -> dict:
    opportunity_id = _OPPORTUNITY_IDS[index % len(_OPPORTUNITY_IDS)]
    requirements = [
        _requirement(
            "Full-stack development using React/TypeScript/Node.js",
            "project_based / partial",
            "Project-based full-stack evidence.",
        ),
        _requirement(
            "Java/Spring Boot",
            "unproven / gap",
            "No Java/Spring Boot evidence.",
        ),
    ]
    employer_intelligence = employer_link
    if employer_intelligence is None:
        employer_intelligence = _employer_link(
            index + 1, f"https://example.com/{opportunity_id}"
        )
    return {
        "opportunity": {
            "opportunity_id": opportunity_id,
            "job_title": "Example Full Stack Developer",
            "company": "Example Employer",
            "canonical_url": f"https://example.com/jobs/{opportunity_id}",
            "location": "India",
            "work_mode": "Hybrid",
            "employment_type": "Full-time",
            "experience_required": "0-5 years",
        },
        "assessment": {
            "assessment_id": index + 1,
            "assessment_status": "ASSESSED",
            "assessment_outcome": assessment_outcome,
            "missing_information": ["Full job description and all explicit requirements."],
            "assessed_at": "2026-12-22T00:00:00+00:00",
            "evidence": {
                "candidate_profile": _candidate_profile(),
                "job_requirements": requirements,
                "missing_information": [
                    "Full job description and all explicit requirements.",
                    "Whether requirements are mandatory, preferred, or unclear.",
                ],
                "uncertainty": (
                    "Insufficient information; not a rejection."
                ),
                "recommendation": "DEFER - insufficient information.",
                "l1": {"l1_id": index + 10},
                "assessment": {
                    "notes": "The listing is truncated; no terminal outcome is supported.",
                    "professional_vs_project": (
                        "The candidate has no documented professional "
                        "software-development employment; project work is not "
                        "professional employment."
                    ),
                    "alternative_experience_acceptance": (
                        "Unclear: the listing does not state whether equivalent "
                        "or project-based experience is accepted."
                    ),
                    "employer_flexibility": "Not established from the available listing.",
                    "missing_information": [],
                },
            },
            "assessment_block": {
                "notes": "The listing is truncated; no terminal outcome is supported.",
                "professional_vs_project": (
                    "The candidate has no documented professional "
                    "software-development employment; project work is not "
                    "professional employment."
                ),
                "alternative_experience_acceptance": (
                    "Unclear: the listing does not state whether equivalent "
                    "or project-based experience is accepted."
                ),
                "employer_flexibility": "Not established from the available listing.",
                "missing_information": [],
            },
            "assessment_input_sha256": "0" * 64,
            "prompt_version": "l2-manifest-1",
            "model": "upstage/solar-mini-4-5:free",
            "l1_from_evidence": {"l1_id": index + 10},
        },
        "l1": {"l1_id": index + 10},
        "l2": {"l2_id": index + 1},
        "decision": {"decision_id": index + 100, "final_outcome": decision_outcome},
        "employer_links": [employer_intelligence],
        "primary_employer_intelligence": employer_intelligence,
    }


def _evidence(opportunities: list[dict]) -> dict:
    return {
        "run": {
            "run_id": "jq-test-20261222t000000z",
            "candidate_id": "candidate",
            "policy_id": "policy",
            "status": "Completed",
            "current_stage": "complete",
            "finished_at": "2026-12-22T00:00:00+00:00",
        },
        "opportunities": opportunities,
        "candidate_profile_consistent": True,
    }


def _five_insufficient() -> list[dict]:
    return [_opportunity(index) for index in range(5)]


def test_career_decision_support_operation_registered_and_dispatched(
    monkeypatch,
) -> None:
    calls: list[dict] = []

    def fake_report(payload: dict) -> dict:
        calls.append(payload)
        return {"ok": True, "run_id": "run_test", "count": 1, "report": {}, "markdown": ""}

    monkeypatch.setattr(
        jobquest_cli.career_decision_support,
        "report_career_decision_support",
        fake_report,
    )

    assert "career_decision_support.report" in jobquest_cli.SUPPORTED_OPERATIONS
    result, exit_code = jobquest_cli.handle_request(
        {
            "version": 1,
            "operation": "career_decision_support.report",
            "payload": {"run_id": "run_test"},
        }
    )

    assert exit_code == 0
    assert result["ok"] is True
    assert result["result"]["count"] == 1
    assert calls == [{"run_id": "run_test"}]


def test_career_decision_support_missing_run_id_is_invalid_request() -> None:
    result, exit_code = jobquest_cli.handle_request(
        {
            "version": 1,
            "operation": "career_decision_support.report",
            "payload": {},
        }
    )

    assert exit_code == 2
    assert result["ok"] is False
    assert result["error"]["code"] == "INVALID_REQUEST"


def test_five_insufficient_opportunities_produce_information_gated_report() -> None:
    report = career_decision_support.build_career_decision_support(
        _evidence(_five_insufficient()),
        generated_at="2026-12-22T00:00:00+00:00",
    )

    assert report["status"]["assessment_outcome_counts"] == {
        "SUITABLE": 0,
        "NOT_SUITABLE": 0,
        "INSUFFICIENT_INFORMATION": 5,
    }
    assert report["status"]["screening_decision_counts"]["DEFER"] == 5
    assert report["status"]["all_insufficient_information"] is True
    assert report["status"]["report_status"] == "information_gated"
    assert report["verification"]["all_checks_passed"] is True
    assert report["execution"]["database_writes"] == 0
    assert report["execution"]["model_calls"] == 0

    markdown = career_decision_support.render_markdown(report)
    for opportunity_id in _OPPORTUNITY_IDS:
        assert opportunity_id in markdown
    assert "INSUFFICIENT_INFORMATION" in markdown
    assert "DEFER" in markdown
    assert "not a rejection" in markdown.casefold()
    assert "No application was submitted" in markdown
    assert "https://example.com/opp_2c184959169f4c6ab4cd" in markdown
    assert "the candidate makes the final decision" in markdown.casefold()


def test_mixed_outcomes_are_counted_without_ranking() -> None:
    opportunities = [
        _opportunity(0, assessment_outcome="SUITABLE", decision_outcome="RETAIN"),
        _opportunity(1, assessment_outcome="NOT_SUITABLE", decision_outcome="EXCLUDE"),
        _opportunity(2, assessment_outcome="INSUFFICIENT_INFORMATION"),
    ]
    report = career_decision_support.build_career_decision_support(
        _evidence(opportunities),
        generated_at="2026-12-22T00:00:00+00:00",
    )

    assert report["status"]["assessment_outcome_counts"]["SUITABLE"] == 1
    assert report["status"]["assessment_outcome_counts"]["NOT_SUITABLE"] == 1
    assert report["status"]["assessment_outcome_counts"]["INSUFFICIENT_INFORMATION"] == 1
    assert report["status"]["report_status"] == "mixed_or_terminal"
    assert report["status"]["all_insufficient_information"] is False


def test_mixed_four_opportunity_report_does_not_reuse_five_opportunity_claims() -> None:
    opportunities = [
        _opportunity(0, assessment_outcome="SUITABLE", decision_outcome="RETAIN"),
        _opportunity(1, assessment_outcome="NOT_SUITABLE", decision_outcome="EXCLUDE"),
        _opportunity(2, assessment_outcome="INSUFFICIENT_INFORMATION"),
        _opportunity(3, assessment_outcome="SUITABLE", decision_outcome="RETAIN"),
    ]
    report = career_decision_support.build_career_decision_support(
        _evidence(opportunities),
        generated_at="2026-12-22T00:00:00+00:00",
    )

    assert report["status"]["summary"].startswith("4 scoped opportunities")
    assert "all five" not in report["recommendations"]["immediate_recommendation"].casefold()
    assert "five scoped" not in report["recommendations"]["immediate_recommendation"].casefold()
    assert not any("all five" in item.casefold() for item in report["limitations"])
    markdown = career_decision_support.render_markdown(report)
    assert "All five scoped canonical assessments are INSUFFICIENT_INFORMATION" not in markdown
    assert "the five are not comparable" not in markdown
