"""Offline tests for focused Level 2 research brief validation and integration.

The tests use synthetic sources and findings. They do not perform web searches,
fetch URLs, call a JobQuest-side model/proxy/broker, or touch production research infrastructure.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

import pytest
import yaml

from scripts import resume_intelligence_core as core
import scripts.resume_intelligence_integration as integration
from scripts.resume_intelligence_research import (
    ResearchBrief,
    ResearchError,
    load_research_brief,
    research_status_summary,
    research_to_market_requirements,
    validate_research_brief,
)
from tests.test_resume_intelligence_integration_offline import (
    CANDIDATE,
    JOBS,
    PREFERENCES,
    RESUME,
    _FakeModel,
    _valid_payload,
    _fixture_paths,
)


@pytest.fixture(autouse=True)
def _completion_json_fixture(tmp_path: Path) -> None:
    # The CLI no longer has a default JobQuest-side model/proxy path.
    (tmp_path / "completion.json").write_text("{}", encoding="utf-8")


SOURCE = {
    "source_id": "S1",
    "title": "Example industry report",
    "source_type": "industry_report",
    "reference": "https://example.com/report",
    "publisher": "Example Institute",
    "published_at": "2026-01-15",
    "accessed_at": "2026-12-16",
    "limitations": "Self-reported survey.",
    "attribution": "Example Institute",
}
MODEL_SOURCE = {
    "source_id": "MODEL",
    "title": "Hermes model inference",
    "source_type": "model_inference",
    "reference": "Hermes model inference",
}


def _finding(
    finding_id: str,
    claim: str,
    status: str,
    *,
    relevance: list[str],
    source_ids: list[str],
    source_attribution: str,
    limitations: str = "Known limitation.",
    uncertainty: str = "Known uncertainty.",
    candidate_confirmation_required: bool = False,
    candidate_confirmation_question: str = "",
) -> dict[str, Any]:
    return {
        "finding_id": finding_id,
        "claim": claim,
        "status": status,
        "relevance": relevance,
        "source_ids": source_ids,
        "source_attribution": source_attribution,
        "published_at": "2026-01-15",
        "accessed_at": "2026-12-16",
        "limitations": limitations,
        "uncertainty": uncertainty,
        "candidate_confirmation_required": candidate_confirmation_required,
        "candidate_confirmation_question": candidate_confirmation_question,
    }


def _brief(
    findings: list[dict[str, Any]],
    *,
    sources: list[dict[str, Any]] | None = None,
    target_roles: list[str] | None = None,
    target_domains: list[str] | None = None,
    adjacent_roles: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": "1",
        "level": "Level 2",
        "prepared_at": "2026-12-16",
        "scope": {
            "career_direction": "AI application and full-stack engineering",
            "target_domains": target_domains
            or ["AI application development", "Full-Stack Development"],
            "target_roles": target_roles or ["Data Engineer"],
            "adjacent_roles": adjacent_roles
            if adjacent_roles is not None
            else [
                {"role": "Backend AI Engineer", "domain": "AI application development"}
            ],
            "research_questions": ["Which skills are increasingly expected?"],
        },
        "methodology": "Focused review of relevant public and employer sources.",
        "brief_limitations": "Not an exhaustive market study.",
        "sources": sources if sources is not None else [SOURCE, MODEL_SOURCE],
        "findings": findings,
    }


def _valid_findings() -> list[dict[str, Any]]:
    return [
        _finding(
            "F1",
            "Data engineering roles increasingly expect Python and SQL orchestration.",
            "verified",
            relevance=["market", "role_expectations", "essential_preferred"],
            source_ids=["S1"],
            source_attribution="Verified against S1.",
            limitations="Self-reported survey.",
            uncertainty="Limited geographic coverage.",
        ),
        _finding(
            "F2",
            "Candidates may also need dbt experience.",
            "model_inference",
            relevance=["role_expectations"],
            source_ids=["MODEL"],
            source_attribution="Model inference (no external source).",
            limitations="Model judgment only.",
            uncertainty="Not externally verified.",
            candidate_confirmation_required=True,
            candidate_confirmation_question="Have you used dbt?",
        ),
        _finding(
            "F3",
            "Remote compensation expectations are unclear.",
            "unanswered",
            relevance=["market"],
            source_ids=[],
            source_attribution="No source located",
            limitations="No source found.",
            uncertainty="Unknown",
        ),
    ]


def test_research_validation_rejects_verified_claim_with_model_only(tmp_path: Path) -> None:
    brief = _brief(
        [
            _finding(
                "F1",
                "Data roles expect Python.",
                "verified",
                relevance=["market"],
                source_ids=["MODEL"],
                source_attribution="Model inference.",
            )
        ]
    )
    with pytest.raises(ResearchError, match="model inference source"):
        validate_research_brief(brief)


def test_research_validation_rejects_unanswered_claim_with_source(tmp_path: Path) -> None:
    brief = _brief(
        [
            _finding(
                "F1",
                "Data roles expect Python.",
                "unanswered",
                relevance=["market"],
                source_ids=["S1"],
                source_attribution="No source located",
            )
        ]
    )
    with pytest.raises(ResearchError, match="unanswered but cites source_ids"):
        validate_research_brief(brief)


def test_research_validation_requires_limitations_and_uncertainty() -> None:
    brief = _brief(
        [
            _finding(
                "F1",
                "Data roles expect Python.",
                "verified",
                relevance=["market"],
                source_ids=["S1"],
                source_attribution="Verified against S1.",
                limitations="",
                uncertainty="",
            )
        ]
    )
    with pytest.raises(ResearchError, match="limitations"):
        validate_research_brief(brief)
    with pytest.raises(ResearchError, match="uncertainty"):
        validate_research_brief(
            _brief(
                [
                    _finding(
                        "F1",
                        "Data roles expect Python.",
                        "verified",
                        relevance=["market"],
                        source_ids=["S1"],
                        source_attribution="Verified against S1.",
                        uncertainty="",
                    )
                ]
            )
        )


def test_research_validation_rejects_null_limitations_or_uncertainty() -> None:
    findings = _valid_findings()
    findings[0].pop("limitations")
    with pytest.raises(ResearchError, match="limitations"):
        validate_research_brief(_brief(findings))
    findings = _valid_findings()
    findings[0]["uncertainty"] = None
    with pytest.raises(ResearchError, match="uncertainty"):
        validate_research_brief(_brief(findings))


def test_research_validation_rejects_unknown_source_and_status() -> None:
    with pytest.raises(ResearchError, match="unknown source_id"):
        validate_research_brief(
            _brief(
                [
                    _finding(
                        "F1",
                        "Data roles expect Python.",
                        "verified",
                        relevance=["market"],
                        source_ids=["MISSING"],
                        source_attribution="Verified.",
                    )
                ]
            )
        )
    invalid = _finding(
        "F1",
        "Data roles expect Python.",
        "maybe",
        relevance=["market"],
        source_ids=[],
        source_attribution="No source located",
    )
    invalid["limitations"] = "Known limitation."
    invalid["uncertainty"] = "Known uncertainty."
    with pytest.raises(ResearchError, match="status is invalid"):
        validate_research_brief(_brief([invalid]))


def test_research_validation_rejects_adjacent_role_outside_target_domains() -> None:
    brief = _brief(
        _valid_findings(),
        adjacent_roles=[
            {"role": "Maritime Logistics Operations Manager", "domain": "Maritime logistics"}
        ],
    )
    with pytest.raises(ResearchError, match="not one of research.scope.target_domains"):
        validate_research_brief(brief)


def test_research_validation_rejects_target_domain_outside_allowed_domains() -> None:
    brief = _brief(
        _valid_findings(),
        target_domains=["AI application development", "Maritime logistics"],
    )
    with pytest.raises(ResearchError, match="not in the explicitly selected"):
        validate_research_brief(
            brief,
            allowed_domains=["AI application development", "Full-Stack Development"],
        )


def test_research_validation_accepts_domains_within_explicit_selection() -> None:
    brief = validate_research_brief(
        _brief(_valid_findings()),
        allowed_domains=["AI application development", "Full-Stack Development"],
    )
    assert brief.scope.target_domains == (
        "AI application development",
        "Full-Stack Development",
    )
    assert brief.scope.adjacent_roles[0].role == "Backend AI Engineer"


def test_research_validation_rejects_adjacent_role_domain_not_in_target_domains() -> None:
    brief = _brief(
        _valid_findings(),
        adjacent_roles=[
            {"role": "Backend AI Engineer", "domain": "Business Analysis"}
        ],
    )
    with pytest.raises(ResearchError, match="not one of research.scope.target_domains"):
        validate_research_brief(brief)


def test_research_to_market_requirements_uses_only_verified_market_findings() -> None:
    brief = validate_research_brief(_brief(_valid_findings()))
    records = research_to_market_requirements(brief)
    assert len(records) == 1
    record = records[0]
    assert record["opportunity_id"] == "market-research-F1"
    assert record["research"]["finding_id"] == "F1"
    assert record["research"]["classification"] == "EXTERNALLY_VERIFIED"
    assert "https://example.com/report" in record["research"]["source_reference"]
    assert "Python and SQL orchestration" in record["requirements"][0]
    assert all("dbt" not in item["requirements"][0] for item in records)
    assert all("compensation" not in item["requirements"][0] for item in records)
    assert research_status_summary(brief) == {
        "verified": 1,
        "model_inference": 1,
        "unanswered": 1,
        "verified_market_requirements_used": 1,
    }


def test_research_to_market_requirements_excludes_non_market_relevance() -> None:
    brief = validate_research_brief(
        _brief(
            [
                _finding(
                    "F1",
                    "Adjacent roles may value data governance.",
                    "verified",
                    relevance=["adjacent_roles"],
                    source_ids=["S1"],
                    source_attribution="Verified against S1.",
                )
            ]
        )
    )
    assert research_to_market_requirements(brief) == ()


def test_load_research_brief_reads_and_validates_file(tmp_path: Path) -> None:
    path = tmp_path / "research.json"
    path.write_text(json.dumps(_brief(_valid_findings())), encoding="utf-8")
    brief = load_research_brief(path)
    assert brief.scope.target_roles == ("Data Engineer",)
    assert len(brief.findings) == 3
    assert research_status_summary(brief)["verified_market_requirements_used"] == 1


def test_load_research_brief_fails_closed_for_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ResearchError, match="unable to read research brief"):
        load_research_brief(tmp_path / "missing.json")


def test_level2_cli_uses_verified_research_and_reports_provenance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    research_path = tmp_path / "research.json"
    research_path.write_text(
        json.dumps(_brief(_valid_findings())),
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
                "--level",
                "2",
                "--research-json",
                str(research_path),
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
    assert payload["level"] == "Level 2"
    assert payload["research_status"] == {
        "verified": 1,
        "model_inference": 1,
        "unanswered": 1,
        "verified_market_requirements_used": 1,
    }
    assert payload["research_source"] == f"research brief JSON: {research_path}"
    assert payload["report"].startswith("# Resume Intelligence")
    assert "## Market research" in payload["report"]
    assert "Deeper research: included" in payload["report"]
    assert "deeper market/employer research included" in payload["report"]
    assert "Level 2" not in payload["report"]
    assert "F1 — VERIFIED" in payload["report"]
    assert "F2 — MODEL INFERENCE" in payload["report"]
    assert "F3 — UNANSWERED" in payload["report"]
    assert "https://example.com/report" in payload["report"]
    assert "published 2026-01-15" in payload["report"]
    assert "accessed 2026-12-16" in payload["report"]
    assert "Self-reported survey." in payload["report"]
    assert "Limited geographic coverage." in payload["report"]
    assert "Model judgment only." in payload["report"]
    assert "Not externally verified." in payload["report"]
    assert "Used as a verified market requirement: no" in payload["report"]
    assert "Candidate confirmation: Have you used dbt?" in payload["report"]

    market_records = [
        record
        for record in payload["evidence"]
        if record["source_type"] == "MARKET_REQUIREMENT"
    ]
    assert len(market_records) == 1
    assert "Python and SQL orchestration" in market_records[0]["claim_or_capability"]
    assert market_records[0]["classification"] == "EXTERNALLY_VERIFIED"
    assert "https://example.com/report" in market_records[0]["source_reference"]
    assert all("dbt" not in record["claim_or_capability"] for record in market_records)
    assert all("compensation" not in record["claim_or_capability"] for record in market_records)


def test_level2_cli_passes_research_evidence_and_level2_stage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    research_path = tmp_path / "research.json"
    research_path.write_text(
        json.dumps(_brief(_valid_findings())),
        encoding="utf-8",
    )
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")

    original_run = integration.run_resume_intelligence
    captured: dict[str, Any] = {}

    def fake_run(**kwargs: Any) -> core.AnalysisResult:
        captured.update(kwargs)
        model = _FakeModel(_valid_payload())
        kwargs["model"] = model
        captured["model"] = model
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
                "--level",
                "2",
                "--research-json",
                str(research_path),
                "--json-out",
                str(tmp_path / "result.json"),
                "--completion-json",
                str(tmp_path / "completion.json"),
            ]
        )
        == 0
    )

    assert captured["level"] == "Level 2"
    research_brief = captured["research_brief"]
    assert isinstance(research_brief, ResearchBrief)
    assert research_brief.scope.target_roles == ("Data Engineer",)
    assert research_brief.scope.target_domains == (
        "AI application development",
        "Full-Stack Development",
    )
    assert research_brief.scope.adjacent_roles[0].role == "Backend AI Engineer"
    assert research_brief.scope.adjacent_roles[0].domain == "AI application development"
    model = captured["model"]
    assert model.calls[0][0] == "RESUME_INTELLIGENCE_LEVEL_2"
    assert "Level 2" in model.calls[0][2]
    assert "verified market research" in model.calls[0][2]
    assert "Python and SQL orchestration" in model.calls[0][2]


def test_research_domains_use_explicit_candidate_selection(
    tmp_path: Path,
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    candidate_obj = yaml.safe_load(candidate_path.read_text(encoding="utf-8"))
    preferences_obj = yaml.safe_load(preferences_path.read_text(encoding="utf-8"))
    candidate_obj["candidate"]["career_interests"]["domains"] = [
        "AI application development",
        "Full-Stack Development",
    ]
    candidate_path.write_text(yaml.safe_dump(candidate_obj), encoding="utf-8")
    allowed = integration._research_allowed_domains(candidate_obj, preferences_obj)
    assert allowed is not None
    assert "AI application development" in allowed
    with pytest.raises(ResearchError, match="not in the explicitly selected"):
        validate_research_brief(
            _brief(
                _valid_findings(),
                target_domains=["Maritime logistics"],
                adjacent_roles=[
                    {
                        "role": "Maritime Logistics Operations Manager",
                        "domain": "Maritime logistics",
                    }
                ],
            ),
            allowed_domains=allowed,
        )


def test_level2_enforces_candidate_selected_target_domains(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    candidate_obj = yaml.safe_load(candidate_path.read_text(encoding="utf-8"))
    candidate_obj["candidate"]["career_interests"]["domains"] = [
        "AI application development"
    ]
    candidate_path.write_text(yaml.safe_dump(candidate_obj), encoding="utf-8")

    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    resume_path = tmp_path / "resume.txt"
    resume_path.write_text(RESUME, encoding="utf-8")

    original_run = integration.run_resume_intelligence

    def fake_run(**kwargs: Any) -> core.AnalysisResult:
        kwargs["model"] = _FakeModel(_valid_payload())
        return original_run(**kwargs)

    monkeypatch.setattr(integration, "run_resume_intelligence", fake_run)

    invalid_research = tmp_path / "invalid-research.json"
    invalid_research.write_text(
        json.dumps(
            _brief(
                _valid_findings(),
                target_domains=["Maritime logistics"],
                adjacent_roles=[
                    {
                        "role": "Maritime Logistics Operations Manager",
                        "domain": "Maritime logistics",
                    }
                ],
            )
        ),
        encoding="utf-8",
    )
    invalid_report = tmp_path / "invalid-report.md"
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
                "--level",
                "2",
                "--research-json",
                str(invalid_research),
                "--out",
                str(invalid_report),
                "--completion-json",
                str(tmp_path / "completion.json"),
            ]
        )
        == 2
    )
    assert "target domain" in capsys.readouterr().err.lower()
    assert not invalid_report.exists()

    valid_research = tmp_path / "valid-research.json"
    valid_research.write_text(
        json.dumps(
            _brief(
                _valid_findings(),
                target_domains=["AI application development"],
                adjacent_roles=[
                    {
                        "role": "Backend AI Engineer",
                        "domain": "AI application development",
                    }
                ],
            )
        ),
        encoding="utf-8",
    )
    valid_report = tmp_path / "valid-report.md"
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
                "--level",
                "2",
                "--research-json",
                str(valid_research),
                "--out",
                str(valid_report),
                "--completion-json",
                str(tmp_path / "completion.json"),
            ]
        )
        == 0
    )
    assert valid_report.exists()
    assert "AI application development" in valid_report.read_text(encoding="utf-8")


def test_level2_requires_research_brief(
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
                "--level",
                "2",
            ]
        )
    assert exc.value.code == 2
    assert "--research-json" in capsys.readouterr().err


def test_level1_rejects_research_brief(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    research_path = tmp_path / "research.json"
    research_path.write_text(
        json.dumps(_brief(_valid_findings())),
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
                "--level",
                "1",
                "--research-json",
                str(research_path),
            ]
        )
    assert exc.value.code == 2
    assert "--level 2" in capsys.readouterr().err


def test_level2_rejects_invalid_brief_without_outputs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    candidate_path, preferences_path = _fixture_paths(tmp_path)
    opportunities_path = tmp_path / "opportunities.json"
    opportunities_path.write_text(
        json.dumps({"opportunities": JOBS}),
        encoding="utf-8",
    )
    research_path = tmp_path / "research.json"
    research_path.write_text(
        json.dumps(
            _brief(
                [
                    _finding(
                        "F1",
                        "Data roles expect Python.",
                        "verified",
                        relevance=["market"],
                        source_ids=["MODEL"],
                        source_attribution="Model inference.",
                    )
                ]
            )
        ),
        encoding="utf-8",
    )
    report_path = tmp_path / "report.md"
    json_path = tmp_path / "result.json"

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
                "--level",
                "2",
                "--research-json",
                str(research_path),
                "--out",
                str(report_path),
                "--json-out",
                str(json_path),
            ]
        )
        == 2
    )
    assert "model inference source" in capsys.readouterr().err
    assert not report_path.exists()
    assert not json_path.exists()