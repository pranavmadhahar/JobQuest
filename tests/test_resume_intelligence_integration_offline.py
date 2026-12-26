"""Offline integration tests for the Resume Intelligence capability.

The default analysis uses the Level 1 evidence base; optional deeper research is
an internal extension. Tests use synthetic candidate/resume fixtures, an injected
offline model, and temporary JSON repositories. They do not call the Hermes
proxy, PostgreSQL, Sheets, Gmail, discovery, or research adapters.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
from typing import Any, Mapping

import pytest
import yaml

from scripts import resume_intelligence_core as core
import scripts.resume_intelligence_integration as integration


CANDIDATE: dict[str, Any] = {
    "schema_version": 1,
    "candidate": {
        "id": "integration-candidate-1",
        "name": "Integration Candidate",
        "resume": {
            "provider": "local",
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
            "skills": ["SQL", "Python"],
            "projects": [],
            "certifications": [],
        },
        "supplementary_information": {
            "achievements": [],
            "transferable_skills": [],
        },
        "career_interests": {
            "roles": ["Data Engineer"],
            "adjacent_specialisations": [],
        },
    },
}

PREFERENCES: dict[str, Any] = {
    "schema_version": 1,
    "job_search": {"target_roles": ["Data Engineer"]},
}

RESUME = """RESUME

Professional Summary
Data analyst with SQL reporting experience.

Professional Experience
Acme Corp — Data Analyst (2020-2024)
- Built weekly reports in SQL and Excel.
- Reduced reporting effort by 8 hours per week.
- Presented findings to stakeholders.

Projects
Sales Dashboard
- Built a Python/SQL dashboard.

Limitations
No production Kubernetes experience.
"""

JOBS: list[dict[str, Any]] = [
    {
        "opportunity_id": "opp-1",
        "job_title": "Data Engineer",
        "company": "Acme",
        "source_type": "job_description",
        "description": "Requirements:\n- Python\n- SQL\n- data pipelines\n- Airflow",
    },
    {
        "opportunity_id": "opp-2",
        "job_title": "Ruby Engineer",
        "company": "Beta",
        "source_type": "job_description",
        "description": "Requirements:\n- Ruby on Rails",
    },
]

DEEPER_BRIEF: dict[str, Any] = {
    "schema_version": "1",
    "level": "Level 2",
    "prepared_at": "2026-12-16",
    "scope": {
        "career_direction": "Data engineering",
        "target_domains": ["Data engineering"],
        "target_roles": ["Data Engineer"],
        "adjacent_roles": [
            {"role": "Backend Data Engineer", "domain": "Data engineering"}
        ],
        "research_questions": ["Which skills are increasingly expected?"],
    },
    "methodology": "Focused review of relevant public and employer sources.",
    "brief_limitations": "Not an exhaustive market study.",
    "sources": [
        {
            "source_id": "S1",
            "title": "Example data engineering report",
            "source_type": "industry_report",
            "reference": "https://example.com/data-engineering",
            "publisher": "Example Institute",
            "published_at": "2026-01-15",
            "accessed_at": "2026-12-16",
            "limitations": "Self-reported survey.",
            "attribution": "Example Institute",
        }
    ],
    "findings": [
        {
            "finding_id": "F1",
            "claim": "Data engineering roles increasingly expect Python and SQL orchestration.",
            "status": "verified",
            "relevance": ["market", "role_expectations", "essential_preferred"],
            "source_ids": ["S1"],
            "source_attribution": "Verified against S1.",
            "published_at": "2026-01-15",
            "accessed_at": "2026-12-16",
            "limitations": "Self-reported survey.",
            "uncertainty": "Limited geographic coverage.",
            "candidate_confirmation_required": False,
            "candidate_confirmation_question": "",
        }
    ],
}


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


@pytest.fixture(autouse=True)
def _completion_json_fixture(tmp_path: Path) -> None:
    # Direct CLI execution requires an explicit Hermes-supplied completion.
    # These CLI tests inject the analysis through run_resume_intelligence; the
    # file only satisfies the no-default-proxy CLI boundary.
    (tmp_path / "completion.json").write_text("{}", encoding="utf-8")


def _eid(
    evidence: list[core.EvidenceRecord],
    *,
    source_type: str | None = None,
    contains: str | None = None,
) -> str:
    for record in evidence:
        if source_type is not None and record.source_type != source_type:
            continue
        if contains is not None and contains.lower() not in record.claim_or_capability.lower():
            continue
        return record.evidence_id
    raise AssertionError("expected evidence record not found")


def _claim(claim_id: str, text: str, evidence_ids: list[str]) -> dict[str, Any]:
    return {"claim_id": claim_id, "text": text, "evidence_ids": evidence_ids}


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
) -> dict[str, Any]:
    findings_list = list(findings)
    if not any(finding["dimension"] == "FORMATTING_PARSING" for finding in findings_list):
        findings_list.insert(
            0,
            _finding("ats-fmt-001", "FORMATTING_PARSING", "NOT_ASSESSABLE"),
        )
    return {
        "schema_version": core.ATS_SCHEMA_VERSION,
        "target_roles_or_specialisations": ["Data Engineer"],
        "requirement_evidence_ids": requirement_evidence_ids or [],
        "basis": basis,
        "input_format": "PLAIN_TEXT",
        "parser_tested": False,
        "findings": findings_list,
    }


def _recommendation(
    *,
    evidence_id: str,
    requirement_id: str,
    claim_text: str,
    **overrides: Any,
) -> dict[str, Any]:
    recommendation: dict[str, Any] = {
        "recommendation_id": "ri-001",
        "category": "UNDERREPRESENTED_EXPERIENCE",
        "priority": "MEDIUM",
        "relevant_section": "Professional Experience",
        "evidence_ids": [evidence_id],
        "issue_or_opportunity": "UNDERREPRESENTED_EVIDENCE",
        "claims": [_claim("rec-c1", claim_text, [evidence_id])],
        "suggested_wording": claim_text,
        "target_roles_or_specialisations": ["Data Engineer"],
        "ats_market_relevance": "SQL",
        "requirement_evidence_ids": [requirement_id],
        "rationale": "EVIDENCE_DOCUMENTED",
        "confidence": "High",
        "uncertainty": "",
        "candidate_confirmation_question": "",
        "established_vs_inference": "ESTABLISHED",
        "candidate_confirmation_required": False,
        "gap_capability": "",
    }
    recommendation.update(overrides)
    return recommendation


def _payload(
    recommendations: list[dict[str, Any]],
    ats: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": core.SCHEMA_VERSION,
        "recommendations": recommendations,
        "ats": ats,
    }


def _fixture_paths(tmp_path: Path) -> tuple[Path, Path]:
    candidate_path = tmp_path / "candidate.yaml"
    preferences_path = tmp_path / "preferences.yaml"
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")
    CANDIDATE["candidate"]["resume"]["path"] = str(resume_path)
    CANDIDATE["candidate"]["resume"].pop("file_id", None)
    candidate_path.write_text(yaml.safe_dump(CANDIDATE), encoding="utf-8")
    preferences_path.write_text(yaml.safe_dump(PREFERENCES), encoding="utf-8")
    return candidate_path, preferences_path


def _valid_payload() -> dict[str, Any]:
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    sql_resume = _eid(evidence, source_type="RESUME", contains="Built weekly reports in SQL and Excel")
    sql_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    airflow_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="Airflow")
    heading = next(
        record
        for record in evidence
        if record.source_type == "RESUME"
        and record.is_heading
        and record.claim_or_capability == "Professional Experience"
    )
    sql_text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == sql_resume
    )
    recommendation = _recommendation(
        evidence_id=sql_resume,
        requirement_id=sql_job,
        claim_text=sql_text,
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
        ),
        _finding(
            "ats-resp-001",
            "RESPONSIBILITIES_ACHIEVEMENTS",
            "CLEAR",
            resume_evidence_ids=[sql_resume],
            claims=[_claim("ats-c2", sql_text, [sql_resume])],
            candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        ),
        _finding(
            "ats-struct-001",
            "STRUCTURE",
            "CONSISTENT",
            resume_evidence_ids=[heading.evidence_id],
            claims=[_claim("ats-c3", "Professional Experience", [heading.evidence_id])],
            section="Professional Experience",
            candidate_support="PARTIAL_CONTEXT_LIMIT",
        ),
        _finding(
            "ats-kw-002",
            "KEYWORD_TERMINOLOGY",
            "EVIDENCE_INSUFFICIENT",
            requirement_evidence_ids=[airflow_job],
            resume_evidence_ids=[],
            claims=[],
            term_or_phrase="Airflow",
            candidate_support="EVIDENCE_INSUFFICIENT",
            candidate_confirmation_required=True,
            candidate_confirmation_question=(
                "Does the candidate have any Airflow experience not mentioned in the resume?"
            ),
            established_vs_inference="INFERRED",
        ),
        _finding("ats-fmt-002", "FORMATTING_PARSING", "NOT_ASSESSABLE"),
    )
    return _payload([recommendation], ats)


def _profile_only_payload() -> dict[str, Any]:
    """A valid payload whose only candidate evidence is the structured profile."""

    evidence = core.build_evidence(CANDIDATE, "", JOBS)
    profile_resp = _eid(
        evidence,
        source_type="CANDIDATE_PROFILE",
        contains="Built weekly reports in SQL and Excel",
    )
    profile_ach = _eid(
        evidence,
        source_type="CANDIDATE_PROFILE",
        contains="Reduced reporting effort",
    )
    sql_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    airflow_job = _eid(
        evidence, source_type="JOB_DESCRIPTION", contains="Airflow"
    )
    resp_text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == profile_resp
    )
    ach_text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == profile_ach
    )
    recommendation = _recommendation(
        evidence_id=profile_resp,
        requirement_id=sql_job,
        claim_text=resp_text,
    )
    ats = _ats(
        _finding(
            "ats-kw-001",
            "KEYWORD_TERMINOLOGY",
            "ALIGNED",
            requirement_evidence_ids=[sql_job],
            resume_evidence_ids=[profile_resp],
            claims=[_claim("ats-c1", resp_text, [profile_resp])],
            term_or_phrase="SQL",
            candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        ),
        _finding(
            "ats-resp-001",
            "RESPONSIBILITIES_ACHIEVEMENTS",
            "CLEAR",
            resume_evidence_ids=[profile_ach],
            claims=[_claim("ats-c2", ach_text, [profile_ach])],
            candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        ),
        _finding(
            "ats-struct-001",
            "STRUCTURE",
            "NOT_ASSESSABLE",
            candidate_support="NOT_APPLICABLE",
        ),
        _finding(
            "ats-kw-002",
            "KEYWORD_TERMINOLOGY",
            "EVIDENCE_INSUFFICIENT",
            requirement_evidence_ids=[airflow_job],
            resume_evidence_ids=[],
            claims=[],
            term_or_phrase="Airflow",
            candidate_support="EVIDENCE_INSUFFICIENT",
            candidate_confirmation_required=True,
            candidate_confirmation_question=(
                "Does the candidate have any Airflow experience not mentioned in the profile?"
            ),
            established_vs_inference="INFERRED",
        ),
        _finding("ats-fmt-002", "FORMATTING_PARSING", "NOT_ASSESSABLE"),
    )
    return _payload([recommendation], ats)


def _valid_payload_docx() -> dict[str, Any]:
    payload = _valid_payload()
    ats = payload["ats"]
    ats["input_format"] = "DOCX"
    ats["document_inspection"] = {
        "input_format": "DOCX",
        "inspected": True,
        "parser_tested": False,
        "structure_metadata": {
            "input_format": "DOCX",
            "paragraph_count": 6,
            "heading_count": 2,
            "table_count": 1,
            "section_count": 1,
        },
        "limitations": (
            "Document structure inspection only; no ATS parser was run."
        ),
    }
    for finding in ats["findings"]:
        if finding["dimension"] == "FORMATTING_PARSING":
            finding["finding_type"] = "ASSESSED"
            finding["candidate_support"] = "NOT_APPLICABLE"
            finding["claims"] = []
            finding["requirement_evidence_ids"] = []
            finding["resume_evidence_ids"] = []
            finding["related_recommendation_ids"] = []
            finding["uncertainty"] = (
                "Document inspection only; no ATS parser was run."
            )
            finding["established_vs_inference"] = "ESTABLISHED"
    return payload


def _write_docx_resume(path: Path) -> Path:
    import docx

    document = docx.Document()
    headings = {"Professional Summary", "Professional Experience", "Projects"}
    for line in RESUME.splitlines():
        if not line.strip():
            continue
        if line.strip() in headings:
            document.add_heading(line.strip(), level=1)
        else:
            document.add_paragraph(line)
    path.write_bytes(b"")
    document.save(str(path))
    return path


def test_integration_docx_resume_uses_document_inspection_not_parser(
    tmp_path: Path,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    docx_path = _write_docx_resume(tmp_path / "resume.docx")
    candidate_path.write_text(
        yaml.safe_dump(
            {
                **CANDIDATE,
                "candidate": {
                    **CANDIDATE["candidate"],
                    "resume": {
                        "provider": "local",
                        "path": str(docx_path),
                        "format": "docx",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    payload = integration.analyze_resume_intelligence(
        candidate_path=candidate_path,
        preferences_path=preferences_path,
        opportunities=JOBS,
        opportunity_source="explicit test opportunities",
        model=_FakeModel(_valid_payload_docx()),
    )

    assert payload["resume_evidence"]["input_format"] == "DOCX"
    assert payload["resume_evidence"]["status"] == "EXTRACTED"
    assert payload["resume_evidence"]["structure"]["heading_count"] >= 2
    assert payload["ats"]["input_format"] == "DOCX"
    assert payload["ats"]["parser_tested"] is False
    inspection = payload["ats"]["document_inspection"]
    assert inspection["inspected"] is True
    assert inspection["parser_tested"] is False
    assert inspection["input_format"] == "DOCX"
    formatting = next(
        finding
        for finding in payload["ats"]["findings"]
        if finding["dimension"] == "FORMATTING_PARSING"
    )
    assert formatting["finding_type"] == "ASSESSED"
    assert formatting["candidate_support"] == "NOT_APPLICABLE"
    assert formatting["claims"] == []
    assert formatting["resume_evidence_ids"] == []
    assert formatting["requirement_evidence_ids"] == []
    assert "Document inspection only; no ATS parser was run." in formatting[
        "uncertainty"
    ]
    report = payload["report"]
    assert "## Resume document" in report
    assert "Resume input format: DOCX" in report
    assert "Document structure inspection is not an ATS parser validation" in report
    assert "Input is DOCX; document structure/metadata inspection is not an ATS parser validation" in report


def test_integration_reuses_candidate_resume_and_evaluated_opportunities(
    tmp_path: Path,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    model = _FakeModel(_valid_payload())

    payload = integration.analyze_resume_intelligence(
        candidate_path=candidate_path,
        preferences_path=preferences_path,
        opportunities=JOBS,
        opportunity_source="explicit test opportunities",
        model=model,
    )

    assert payload["level"] == core.LEVEL
    assert payload["mode"] == "READ_ONLY_ISOLATED"
    assert payload["resume_source"].startswith("local:")
    assert payload["resume_evidence"]["status"] == "EXTRACTED"
    assert payload["resume_evidence"]["input_format"] == "PLAIN_TEXT"
    assert payload["resume_evidence"]["identity"]["provider"] == "local"
    assert payload["resume_evidence"]["structure"]["paragraph_count"] > 0
    assert len(payload["recommendations"]) == 1
    assert payload["recommendations"][0]["category"] == "UNDERREPRESENTED_EXPERIENCE"
    assert payload["ats"]["input_format"] == "PLAIN_TEXT"
    assert payload["ats"]["parser_tested"] is False
    dimensions = {finding["dimension"] for finding in payload["ats"]["findings"]}
    assert dimensions == {
        "KEYWORD_TERMINOLOGY",
        "RESPONSIBILITIES_ACHIEVEMENTS",
        "STRUCTURE",
        "FORMATTING_PARSING",
    }
    formatting = next(
        finding
        for finding in payload["ats"]["findings"]
        if finding["dimension"] == "FORMATTING_PARSING"
    )
    assert formatting["finding_type"] == "NOT_ASSESSABLE"
    assert formatting["claims"] == []
    assert formatting["resume_evidence_ids"] == []
    assert formatting["requirement_evidence_ids"] == []
    assert formatting["candidate_support"] == "NOT_APPLICABLE"

    report = payload["report"]
    assert "## Resume document" in report
    assert "Resume extraction status: EXTRACTED" in report
    assert "Resume input format: PLAIN_TEXT" in report
    assert "## Candidate evidence considered" in report
    assert "## Opportunities and requirements considered" in report
    assert "## Recommendations" in report
    assert "## ATS assessment (cross-cutting)" in report
    assert "## Candidate confirmation questions" in report
    assert "## Established facts, inferences and unknowns" in report
    assert "Airflow experience not mentioned in the resume" in report
    assert "No parser was tested" in report
    assert "plain text" in report.lower()
    json.dumps(payload)
    assert model.calls and model.calls[0][0] == "RESUME_INTELLIGENCE_LEVEL_1"


def test_integration_requires_actual_resume_document(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    candidate_path.write_text(
        yaml.safe_dump(
            {
                **CANDIDATE,
                "candidate": {
                    **CANDIDATE["candidate"],
                    "resume": {
                        "provider": "google_drive",
                        "file_id": "file-id",
                        "format": "docx",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    def fake_load(candidate: Mapping[str, Any], **kwargs: Any):
        raise integration.ResumeAccessError(
            "AUTH_FAILED",
            "Hermes Google Workspace token is expired or revoked. "
            "Re-run the existing setup flow to re-consent.",
        )

    monkeypatch.setattr(integration, "load_resume_evidence", fake_load)
    model = _FakeModel(_valid_payload())
    with pytest.raises(integration.ResumeIntelligenceError, match="expired or revoked"):
        integration.analyze_resume_intelligence(
            candidate_path=candidate_path,
            preferences_path=preferences_path,
            opportunities=JOBS,
            opportunity_source="explicit test opportunities",
            model=model,
        )
    assert model.calls == []


def test_integration_rejects_empty_opportunity_set(tmp_path: Path) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    with pytest.raises(integration.ResumeIntelligenceError, match="at least one"):
        integration.analyze_resume_intelligence(
            candidate_path=candidate_path,
            preferences_path=preferences_path,
            resume_text=RESUME,
            resume_reference="resume.txt",
            opportunities=[],
            opportunity_source="empty test set",
            model=_FakeModel(_valid_payload()),
        )


def test_integration_rejects_fabricated_evidence(tmp_path: Path) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    sql_resume = _eid(evidence, source_type="RESUME", contains="Built weekly reports in SQL and Excel")
    sql_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    sql_text = next(
        record.claim_or_capability
        for record in evidence
        if record.evidence_id == sql_resume
    )
    recommendation = _recommendation(
        evidence_id=sql_resume,
        requirement_id=sql_job,
        claim_text="Expertly transformed enterprise data workflows",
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
        ),
        _finding(
            "ats-resp-001",
            "RESPONSIBILITIES_ACHIEVEMENTS",
            "CLEAR",
            resume_evidence_ids=[sql_resume],
            claims=[_claim("ats-c2", sql_text, [sql_resume])],
            candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        ),
        _finding(
            "ats-struct-001",
            "STRUCTURE",
            "CONSISTENT",
            resume_evidence_ids=[],
            claims=[],
            section="Professional Experience",
            candidate_support="NOT_APPLICABLE",
        ),
        _finding("ats-fmt-002", "FORMATTING_PARSING", "NOT_ASSESSABLE"),
    )

    with pytest.raises(core.AnalysisValidationError, match="verbatim quote"):
        integration.analyze_resume_intelligence(
            candidate_path=candidate_path,
            preferences_path=preferences_path,
            resume_text=RESUME,
            resume_reference="resume.txt",
            opportunities=JOBS,
            opportunity_source="explicit test opportunities",
            model=_FakeModel(_payload([recommendation], ats)),
        )


def test_integration_rejects_ats_keyword_bypass_with_job_language(
    tmp_path: Path,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    evidence = core.build_evidence(CANDIDATE, RESUME, JOBS)
    sql_resume = _eid(evidence, source_type="RESUME", contains="Built weekly reports in SQL and Excel")
    sql_job = _eid(evidence, source_type="JOB_DESCRIPTION", contains="SQL")
    presented = _eid(evidence, source_type="RESUME", contains="Presented findings")
    recommendation = _recommendation(
        evidence_id=sql_resume,
        requirement_id=sql_job,
        claim_text="Built weekly reports in SQL and Excel.",
    )
    ats = _ats(
        _finding(
            "ats-kw-001",
            "KEYWORD_TERMINOLOGY",
            "ALIGNED",
            requirement_evidence_ids=[sql_job],
            resume_evidence_ids=[sql_resume, presented],
            claims=[_claim("ats-c1", "Requires: SQL", [sql_job])],
            term_or_phrase="SQL",
            candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        ),
        _finding(
            "ats-resp-001",
            "RESPONSIBILITIES_ACHIEVEMENTS",
            "CLEAR",
            resume_evidence_ids=[sql_resume],
            claims=[_claim("ats-c2", "Built weekly reports in SQL and Excel.", [sql_resume])],
            candidate_support="SUPPORTED_DIRECT_EMPLOYMENT",
        ),
        _finding(
            "ats-struct-001",
            "STRUCTURE",
            "CONSISTENT",
            resume_evidence_ids=[],
            claims=[],
            section="Professional Experience",
            candidate_support="NOT_APPLICABLE",
        ),
        _finding("ats-fmt-002", "FORMATTING_PARSING", "NOT_ASSESSABLE"),
    )

    with pytest.raises(
        core.AnalysisValidationError,
        match="claim must cite candidate resume evidence",
    ):
        integration.analyze_resume_intelligence(
            candidate_path=candidate_path,
            preferences_path=preferences_path,
            resume_text=RESUME,
            resume_reference="resume.txt",
            opportunities=JOBS,
            opportunity_source="explicit test opportunities",
            model=_FakeModel(_payload([recommendation], ats)),
        )


def _write_json_repository(tmp_path: Path) -> tuple[Path, Path]:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    opportunities_path = data_dir / "opportunities.json"
    checkpoint_path = data_dir / "checkpoint.json"
    opportunities_path.write_text(
        json.dumps(
            {
                "opportunities": {
                    "opp-1": JOBS[0],
                    "opp-2": JOBS[1],
                }
            }
        ),
        encoding="utf-8",
    )
    checkpoint_path.write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "status": "Completed",
                "evaluations": [
                    {
                        "opportunity_id": "opp-1",
                        "version": 1,
                        "stage": "FINAL",
                        "is_current": True,
                        "is_final": True,
                        "finalization_status": "FINALIZED",
                    },
                    {
                        "opportunity_id": "opp-2",
                        "version": 1,
                        "stage": "FINAL",
                        "is_current": False,
                        "is_final": True,
                        "finalization_status": "FINALIZED",
                    },
                    {
                        "opportunity_id": "opp-2",
                        "version": 2,
                        "stage": "FINAL",
                        "is_current": True,
                        "is_final": True,
                        "finalization_status": "PENDING",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return data_dir, checkpoint_path


def test_integration_loads_only_current_final_evaluated_opportunities(
    tmp_path: Path,
) -> None:
    data_dir, checkpoint_path = _write_json_repository(tmp_path)
    loaded = integration.load_evaluated_opportunities(
        run_id="run-1",
        data_dir=data_dir,
    )
    assert [opportunity["opportunity_id"] for opportunity in loaded] == ["opp-1"]

    candidate_path, preferences_path = _fixture_paths(tmp_path)
    model = _FakeModel(_valid_payload())
    payload = integration.analyze_resume_intelligence(
        candidate_path=candidate_path,
        preferences_path=preferences_path,
        resume_text=RESUME,
        resume_reference="resume.txt",
        opportunities=loaded,
        opportunity_source=f"evaluated run checkpoint: run-1 (JSON data directory)",
        run_id="run-1",
        model=model,
    )
    assert "Ruby on Rails" not in payload["report"]
    assert "opp-2" not in json.dumps(payload["recommendations"])
    evidence_text = json.dumps(payload["evidence"])
    assert "Ruby on Rails" not in evidence_text
    assert checkpoint_path.is_file()


def test_integration_is_read_only_and_does_not_write_inputs(
    tmp_path: Path,
) -> None:
    data_dir, checkpoint_path = _write_json_repository(tmp_path)
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")

    paths = [
        candidate_path,
        preferences_path,
        resume_path,
        data_dir / "opportunities.json",
        checkpoint_path,
    ]
    before = {path: path.read_bytes() for path in paths}

    loaded = integration.load_evaluated_opportunities(run_id="run-1", data_dir=data_dir)
    integration.analyze_resume_intelligence(
        candidate_path=candidate_path,
        preferences_path=preferences_path,
        resume_text=RESUME,
        resume_reference="resume.txt",
        opportunities=loaded,
        opportunity_source="evaluated run checkpoint",
        run_id="run-1",
        model=_FakeModel(_valid_payload()),
    )

    after = {path: path.read_bytes() for path in paths}
    assert before == after


def test_load_resume_for_integration_uses_candidate_local_resume(tmp_path: Path) -> None:
    candidate_path, _ = _fixture_paths(tmp_path)
    candidate = integration._load_yaml_mapping(candidate_path, "candidate profile")
    result = integration.load_resume_for_integration(candidate)
    assert result.status == "EXTRACTED"
    assert result.input_format == "PLAIN_TEXT"
    assert result.identity.provider == "local"
    assert result.identity.file_id == str(tmp_path / "resume.txt")
    assert RESUME.strip() in result.text


def test_load_resume_for_integration_google_drive_local_override(
    tmp_path: Path,
) -> None:
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")
    google_candidate = {
        **CANDIDATE,
        "candidate": {
            **CANDIDATE["candidate"],
            "resume": {
                "provider": "google_drive",
                "file_id": "file-id",
                "format": "docx",
            },
        },
    }
    result = integration.load_resume_for_integration(
        google_candidate,
        resume_path=resume_path,
    )
    assert result.status == "EXTRACTED"
    assert result.identity.provider == "local"
    assert result.identity.file_id == str(resume_path)
    assert RESUME.strip() in result.text


def test_load_resume_for_integration_missing_resume_fails_closed(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.txt"
    candidate = {
        **CANDIDATE,
        "candidate": {
            **CANDIDATE["candidate"],
            "resume": {
                "provider": "local",
                "path": str(missing),
            },
        },
    }
    with pytest.raises(integration.ResumeIntelligenceError, match="not found"):
        integration.load_resume_for_integration(candidate)


def test_load_resume_for_integration_rejects_empty_and_binary_inputs(
    tmp_path: Path,
) -> None:
    empty = tmp_path / "empty.txt"
    empty.write_text("   \n\t", encoding="utf-8")
    with pytest.raises(
        integration.ResumeIntelligenceError,
        match="no extractable text",
    ):
        integration.load_resume_for_integration(
            CANDIDATE,
            resume_path=empty,
        )

    binary = tmp_path / "resume.bin"
    binary.write_bytes(b"PK\x03\x04binary-docx")
    with pytest.raises(
        integration.ResumeIntelligenceError,
        match="unsupported resume format",
    ):
        integration.load_resume_for_integration(CANDIDATE, resume_path=binary)

    corrupt_docx = tmp_path / "resume.docx"
    corrupt_docx.write_bytes(b"not a zip")
    with pytest.raises(
        integration.ResumeIntelligenceError,
        match="corrupted",
    ):
        integration.load_resume_for_integration(CANDIDATE, resume_path=corrupt_docx)


def test_load_resume_for_integration_rejects_empty_text() -> None:
    with pytest.raises(integration.ResumeIntelligenceError, match="non-empty"):
        integration.load_resume_for_integration(CANDIDATE, resume_text="   \n")


def test_load_evaluated_opportunities_requires_current_final_evaluation(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "opportunities.json").write_text(
        json.dumps({"opportunities": {"opp-1": JOBS[0]}}),
        encoding="utf-8",
    )
    (data_dir / "checkpoint.json").write_text(
        json.dumps(
            {
                "run_id": "run-pending",
                "status": "Partial",
                "evaluations": [
                    {
                        "opportunity_id": "opp-1",
                        "version": 1,
                        "stage": "FINAL",
                        "is_current": True,
                        "is_final": True,
                        "finalization_status": "PENDING",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(integration.ResumeIntelligenceError, match="no current/final"):
        integration.load_evaluated_opportunities(
            run_id="run-pending",
            data_dir=data_dir,
        )


def test_cli_writes_report_and_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")
    report_path = tmp_path / "report.md"
    json_path = tmp_path / "result.json"

    original_run = integration.run_resume_intelligence

    def fake_run(**kwargs: Any) -> core.AnalysisResult:
        kwargs["model"] = _FakeModel(_valid_payload())
        return original_run(**kwargs)

    monkeypatch.setattr(integration, "run_resume_intelligence", fake_run)

    assert integration.main(
        [
            "--candidate",
            str(candidate_path),
            "--preferences",
            str(preferences_path),
            "--opportunities-json",
            str(opportunities_path),
            "--resume-path",
            str(resume_path),
            "--out",
            str(report_path),
            "--json-out",
            str(json_path),
            "--completion-json",
            str(tmp_path / "completion.json"),
        ]
    ) == 0

    assert report_path.read_text(encoding="utf-8").startswith("# Resume Intelligence")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["mode"] == "READ_ONLY_ISOLATED"
    assert payload["ats"]["input_format"] == "PLAIN_TEXT"
    assert payload["ats"]["parser_tested"] is False
    assert payload["confirmation_questions"]


def test_unified_default_run_is_level1_without_research(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    report_path = tmp_path / "report.md"
    json_path = tmp_path / "result.json"

    original_run = integration.run_resume_intelligence

    def fake_run(**kwargs: Any) -> core.AnalysisResult:
        kwargs["model"] = _FakeModel(_valid_payload())
        return original_run(**kwargs)

    monkeypatch.setattr(integration, "run_resume_intelligence", fake_run)

    assert (
        integration.main(
            [
                "--candidate",
                str(candidate_path),
                "--preferences",
                str(preferences_path),
                "--opportunities-json",
                str(opportunities_path),
                "--resume-path",
                str(tmp_path / "resume.txt"),
                "--out",
                str(report_path),
                "--json-out",
                str(json_path),
                "--completion-json",
                str(tmp_path / "completion.json"),
            ]
        )
        == 0
    )

    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["level"] == core.LEVEL
    assert payload["research_status"] is None
    assert payload["report"].startswith("# Resume Intelligence")
    assert "Deeper research: not run" in payload["report"]
    assert "Deeper market/employer research was not run" in payload["report"]
    assert "This is a Resume Intelligence analysis using existing JobQuest evidence only" in payload["report"]
    assert "Level 1" not in payload["report"]
    assert "Level 2" not in payload["report"]
    assert "Market research (Level 2)" not in payload["report"]


def test_optional_deepening_extends_same_report(
    tmp_path: Path,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    base = integration.analyze_resume_intelligence(
        candidate_path=candidate_path,
        preferences_path=preferences_path,
        opportunities=JOBS,
        opportunity_source="explicit test opportunities",
        model=_FakeModel(_valid_payload()),
    )
    deep = integration.analyze_resume_intelligence(
        candidate_path=candidate_path,
        preferences_path=preferences_path,
        opportunities=JOBS,
        opportunity_source="explicit test opportunities",
        research_brief=DEEPER_BRIEF,
        research_source="focused research brief: example",
        level=core.LEVEL_2,
        model=_FakeModel(_valid_payload()),
    )

    assert base["level"] == core.LEVEL
    assert base["research_status"] is None
    assert deep["level"] == core.LEVEL_2
    assert deep["research_status"] is not None
    assert deep["research_status"]["verified_market_requirements_used"] == 1
    assert deep["resume_evidence"]["status"] == base["resume_evidence"]["status"]
    assert deep["resume_evidence"]["input_format"] == base["resume_evidence"]["input_format"]
    assert deep["resume_source"] == base["resume_source"]
    assert deep["recommendations"] == base["recommendations"]

    for heading in (
        "## Resume document",
        "## Candidate evidence considered",
        "## Opportunities and requirements considered",
        "## Recommendations",
        "## ATS assessment (cross-cutting)",
    ):
        assert heading in deep["report"]
    assert "## Market research" in deep["report"]
    assert "Deeper research: included" in deep["report"]
    assert "Deeper market/employer research was not run" not in deep["report"]
    assert "Level 1" not in deep["report"]
    assert "Level 2" not in deep["report"]


def test_cli_profile_only_is_not_supported(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )

    with pytest.raises(SystemExit) as exc:
        integration.main(
            [
                "--candidate",
                str(candidate_path),
                "--preferences",
                str(preferences_path),
                "--opportunities-json",
                str(opportunities_path),
                "--profile-only",
            ]
        )
    assert exc.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_integration_missing_inputs_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)

    with pytest.raises(integration.ResumeIntelligenceError, match="resume_text"):
        integration.run_resume_intelligence(
            candidate=CANDIDATE,
            preferences=PREFERENCES,
            resume_text="",
            opportunities=JOBS,
            model=_FakeModel(_valid_payload()),
        )

    with pytest.raises(integration.ResumeIntelligenceError, match="run checkpoint not found"):
        integration.load_evaluated_opportunities(
            run_id="missing-run",
            data_dir=tmp_path / "missing-data",
        )

    google_candidate = {
        **CANDIDATE,
        "candidate": {
            **CANDIDATE["candidate"],
            "resume": {
                "provider": "google_drive",
                "file_id": "file-id",
                "format": "docx",
            },
        },
    }

    def fake_load(candidate: Mapping[str, Any], **kwargs: Any):
        raise integration.ResumeAccessError(
            "AUTH_FAILED",
            "Hermes Google Workspace token is expired or revoked. "
            "Re-run the existing setup flow to re-consent.",
        )

    monkeypatch.setattr(integration, "load_resume_evidence", fake_load)
    with pytest.raises(
        integration.ResumeIntelligenceError,
        match="expired or revoked",
    ):
        integration.load_resume_for_integration(google_candidate)


def test_cli_reuses_local_export_for_google_drive_reference(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")
    candidate_path.write_text(
        yaml.safe_dump(
            {
                **CANDIDATE,
                "candidate": {
                    **CANDIDATE["candidate"],
                    "resume": {
                        "provider": "google_drive",
                        "file_id": "file-id",
                        "format": "docx",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    report_path = tmp_path / "report.md"
    json_path = tmp_path / "result.json"

    original_run = integration.run_resume_intelligence

    def fake_run(**kwargs: Any) -> core.AnalysisResult:
        kwargs["model"] = _FakeModel(_valid_payload())
        return original_run(**kwargs)

    monkeypatch.setattr(integration, "run_resume_intelligence", fake_run)

    assert (
        integration.main(
            [
                "--candidate",
                str(candidate_path),
                "--preferences",
                str(preferences_path),
                "--opportunities-json",
                str(opportunities_path),
                "--resume-path",
                str(resume_path),
                "--out",
                str(report_path),
                "--json-out",
                str(json_path),
                "--completion-json",
                str(tmp_path / "completion.json"),
            ]
        )
        == 0
    )

    assert report_path.read_text(encoding="utf-8").startswith("# Resume Intelligence")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["sources"]["resume"].startswith("local:")
    assert "file-id" not in payload["sources"]["resume"]
    assert payload["resume_evidence"]["identity"]["provider"] == "local"
    assert payload["resume_evidence"]["identity"]["file_id"] == str(resume_path)


def test_cli_does_not_write_outputs_when_google_resume_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    candidate_path.write_text(
        yaml.safe_dump(
            {
                **CANDIDATE,
                "candidate": {
                    **CANDIDATE["candidate"],
                    "resume": {
                        "provider": "google_drive",
                        "file_id": "file-id",
                        "format": "docx",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    report_path = tmp_path / "report.md"
    json_path = tmp_path / "result.json"

    def fake_load(candidate: Mapping[str, Any], **kwargs: Any):
        raise integration.ResumeAccessError(
            "AUTH_FAILED",
            "Hermes Google Workspace token is expired or revoked. "
            "Re-run the existing setup flow to re-consent.",
        )

    monkeypatch.setattr(integration, "load_resume_evidence", fake_load)

    assert (
        integration.main(
            [
                "--candidate",
                str(candidate_path),
                "--preferences",
                str(preferences_path),
                "--opportunities-json",
                str(opportunities_path),
                "--out",
                str(report_path),
                "--json-out",
                str(json_path),
                "--completion-json",
                str(tmp_path / "completion.json"),
            ]
        )
        == 2
    )
    assert not report_path.exists()
    assert not json_path.exists()
    assert "expired or revoked" in capsys.readouterr().err


def test_integration_does_not_import_google_provider_modules() -> None:
    source = Path(integration.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    forbidden = {
        "google_workspace",
        "scripts.google_workspace",
        "gmail_api",
        "scripts.gmail_api",
        "googleapiclient",
        "googleapiclient.discovery",
    }
    assert imported.isdisjoint(forbidden)


def test_integration_does_not_import_discovery_or_research_or_pipeline() -> None:
    source = Path(integration.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    called: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            called.add(node.func.id)
    forbidden_imports = {
        "scripts.pipeline",
        "pipeline",
        "scripts.research_verification_adapters",
        "research_verification_adapters",
        "scripts.adaptive_search_planner",
        "adaptive_search_planner",
        "scripts.jobquest_sheets",
        "jobquest_sheets",
        "scripts.gmail",
        "gmail",
    }
    assert not (imported & forbidden_imports)
    assert "run_pipeline" not in called
    assert "research" not in called


def test_ordinary_workflows_do_not_import_resume_integration() -> None:
    for path in (
        Path("scripts/pipeline.py"),
        Path("scripts/jobquest_run.py"),
        Path("scripts/llm_context.py"),
        Path("scripts/jobquest_cli.py"),
        Path("plugins/hermes/tools.py"),
        Path("plugins/hermes/plugin.yaml"),
    ):
        source = path.read_text(encoding="utf-8")
        assert "resume_intelligence_integration" not in source

def test_cli_requires_explicit_completion_and_fails_closed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(json.dumps({"opportunities": JOBS}), encoding="utf-8")
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")

    exit_code = integration.main(
        [
            "--candidate",
            str(candidate_path),
            "--preferences",
            str(preferences_path),
            "--opportunities-json",
            str(opportunities_path),
            "--resume-path",
            str(resume_path),
            "--out",
            str(tmp_path / "report.md"),
            "--json-out",
            str(tmp_path / "result.json"),
        ]
    )
    assert exit_code == 2
    assert "--completion-json" in capsys.readouterr().err
    assert not (tmp_path / "report.md").exists()


def test_cli_with_explicit_completion_uses_injected_source(
    tmp_path: Path,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(json.dumps({"opportunities": JOBS}), encoding="utf-8")
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")
    completion_path = tmp_path / "completion.json"
    completion_path.write_text(json.dumps(_valid_payload()), encoding="utf-8")

    assert (
        integration.main(
            [
                "--candidate",
                str(candidate_path),
                "--preferences",
                str(preferences_path),
                "--opportunities-json",
                str(opportunities_path),
                "--resume-path",
                str(resume_path),
                "--completion-json",
                str(completion_path),
                "--out",
                str(tmp_path / "report.md"),
                "--json-out",
                str(tmp_path / "result.json"),
            ]
        )
        == 0
    )
    payload = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert payload["mode"] == "READ_ONLY_ISOLATED"
    assert payload["recommendations"]


def test_current_assessments_requires_postgres(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)

    with pytest.raises(SystemExit) as exc:
        integration.main(
            [
                "--candidate",
                str(candidate_path),
                "--preferences",
                str(preferences_path),
                "--run-id",
                "run-1",
                "--current-assessments",
                "--completion-json",
                str(tmp_path / "completion.json"),
            ]
        )
    assert exc.value.code == 2
    assert "--current-assessments requires --postgres" in capsys.readouterr().err


def test_current_assessments_rejects_opportunities_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(json.dumps({"opportunities": JOBS}), encoding="utf-8")

    with pytest.raises(SystemExit) as exc:
        integration.main(
            [
                "--candidate",
                str(candidate_path),
                "--preferences",
                str(preferences_path),
                "--opportunities-json",
                str(opportunities_path),
                "--run-id",
                "run-1",
                "--current-assessments",
                "--completion-json",
                str(tmp_path / "completion.json"),
            ]
        )
    assert exc.value.code == 2
    assert "cannot be combined" in capsys.readouterr().err


def test_opportunities_from_career_report_preserves_assessment_and_employer_context() -> None:
    report = {
        "opportunities": [
            {
                "opportunity_id": "opp-1",
                "opportunity": {
                    "opportunity_id": "opp-1",
                    "job_title": "Data Engineer",
                    "company": "Acme",
                },
                "assessment": {
                    "assessment_id": "a1",
                    "assessment_status": "ASSESSED",
                    "assessment_outcome": "INSUFFICIENT_INFORMATION",
                    "requirements": [
                        {"requirement": "Requires: Python"},
                        {"requirement": "Requires: SQL"},
                    ],
                    "job_description_snippet": "Requires: Python\nRequires: SQL",
                    "decision": {"final_outcome": "DEFER"},
                    "uncertainty": "screening context",
                    "candidate_evidence_gaps": ["gap-1"],
                    "candidate_strengths": ["strength-1"],
                },
                "missing_information": ["missing-1"],
                "decision_conditions": ["condition-1"],
                "trade_offs": ["trade-off-1"],
                "employer_intelligence": {
                    "available": True,
                    "primary": {
                        "entity_type": "company",
                        "limitations": ["employer-limit"],
                        "employer_flexibility_evidence": "flex",
                        "experience_alternatives_evidence": "alt",
                    },
                    "links": ["link-1"],
                },
            }
        ]
    }
    opportunities = integration._opportunities_from_career_report(report)
    assert len(opportunities) == 1
    opportunity = opportunities[0]
    assert opportunity["opportunity_id"] == "opp-1"
    assert opportunity["job_title"] == "Data Engineer"
    assert opportunity["requirements"] == ["Requires: Python", "Requires: SQL"]
    assert opportunity["description"] == "Requires: Python Requires: SQL"
    assert opportunity["assessment"]["assessment_outcome"] == "INSUFFICIENT_INFORMATION"
    assert opportunity["decision"] == {"final_outcome": "DEFER"}
    assert opportunity["decision"]["final_outcome"] == "DEFER"
    assert opportunity["assessment"]["missing_information"] == ["missing-1"]
    assert opportunity["assessment"]["candidate_evidence_gaps"] == ["gap-1"]
    assert opportunity["assessment"]["candidate_strengths"] == ["strength-1"]
    assert opportunity["employer_intelligence"]["available"] is True
    assert opportunity["employer_intelligence"]["primary"]["entity_type"] == "company"
    assert opportunity["employer_intelligence"]["links"] == ["link-1"]


def test_validate_career_context_rejects_mismatched_run() -> None:
    report = {"opportunities": [{"opportunity_id": "opp-9"}]}
    with pytest.raises(integration.ResumeIntelligenceError, match="do not match"):
        integration._validate_career_context(
            report,
            [{"opportunity_id": "opp-1"}, {"opportunity_id": "opp-2"}],
            "run-1",
        )


def test_cli_rejects_career_report_with_mismatched_opportunity_ids(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(json.dumps({"opportunities": JOBS}), encoding="utf-8")
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")
    cds_path = tmp_path / "cds.json"
    cds_path.write_text(
        json.dumps({"opportunities": [{"opportunity_id": "opp-9"}]}),
        encoding="utf-8",
    )
    completion_path = tmp_path / "completion.json"
    completion_path.write_text(json.dumps(_valid_payload()), encoding="utf-8")

    assert (
        integration.main(
            [
                "--candidate",
                str(candidate_path),
                "--preferences",
                str(preferences_path),
                "--opportunities-json",
                str(opportunities_path),
                "--resume-path",
                str(resume_path),
                "--completion-json",
                str(completion_path),
                "--career-decision-support-json",
                str(cds_path),
            ]
        )
        == 2
    )
    assert "do not match" in capsys.readouterr().err


def test_load_run_assessed_opportunities_uses_current_assessments() -> None:
    dsn = os.environ.get("JOBQUEST_IT_DATABASE_URL", "")
    if not dsn or not any(
        marker in dsn.lower() for marker in ("disposable", "_it_")
    ):
        pytest.skip("requires a disposable JobQuest PostgreSQL DSN")
    run_id = os.environ.get(
        "JOBQUEST_IT_RUN_ID",
        "jq-fresh-20261222t102600z",
    )
    os.environ["JOBQUEST_DATABASE_URL"] = dsn
    pgpass = os.environ.get("JOBQUEST_IT_PGPASSFILE")
    if pgpass:
        os.environ["PGPASSFILE"] = pgpass

    try:
        opportunities = integration.load_run_assessed_opportunities(
            run_id=run_id,
            postgres=True,
        )
    except integration.ResumeIntelligenceError as exc:
        if "must identify exactly one run" in str(exc):
            pytest.skip("run fixture is absent in this disposable database")
        raise
    assert len(opportunities) == 5
    assert all(
        opportunity["assessment"]["assessment_outcome"]
        == "INSUFFICIENT_INFORMATION"
        for opportunity in opportunities
    )
    assert any(
        opportunity.get("employer_intelligence", {}).get("available")
        for opportunity in opportunities
    )
