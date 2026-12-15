"""Offline tests for employer research and URL verification adapters.

All sources are injected in-memory callables/objects. These tests never make a
live web request, URL request, LLM call, PostgreSQL connection or external API
call.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping

import pytest

from scripts.llm_calls import JsonLLMCallLedger
from scripts.opportunity_repository import JsonOpportunityRepository
from scripts.pipeline import (
    PipelineDependencies,
    run_pipeline,
)
from scripts.research_verification_adapters import (
    ResearchAdapterError,
    URLVerificationAdapterError,
    build_research_adapter,
    build_research_evidence,
    build_url_verification_adapter,
    build_url_verification_attempts,
)
from scripts.run_checkpoint import JsonRunCheckpointRepository
from scripts.verification import URLAttempt, build_url_verification


def _opportunity(**overrides: Any) -> dict[str, Any]:
    opportunity: dict[str, Any] = {
        "opportunity_id": "opp_1",
        "canonical_url": "https://example.com/jobs/1",
        "job_url": "https://example.com/jobs/1",
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "Python role",
        "work_mode": "Remote",
    }
    opportunity.update(overrides)
    return opportunity


def _research_payload(opportunity_id: str = "opp_1") -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "employer": "Acme",
        "employer_attribution": "Direct employer",
        "company_website": "https://acme.example",
        "job_description_available": True,
        "findings": {
            "summary": "Acme states that equivalent experience is accepted.",
            "sources": [
                {
                    "url": "https://acme.example/careers",
                    "title": "Acme careers",
                    "source_type": "official",
                }
            ],
            "limitations": ["Role scope was not listed."],
            "employer_flexibility_evidence": "Explicit",
            "experience_alternatives_evidence": "Equivalent accepted",
        },
    }


def _verification_payload(opportunity_id: str = "opp_1") -> list[URLAttempt]:
    return [
        URLAttempt(
            "accessibility",
            True,
            "reachable",
            http_status=200,
            evidence={"method": "http_get", "final_url": "https://example.com/jobs/1"},
        ),
        URLAttempt("listing_activity", True, "active"),
        URLAttempt(
            "application_destination",
            True,
            "verified_accepting",
            evidence={"method": "manual"},
        ),
    ]


def _research_source(
    payload: Mapping[str, Any] | None = None,
    *,
    error: Exception | None = None,
) -> Callable[[Mapping[str, Any]], Mapping[str, Any]]:
    def source(opportunity: Mapping[str, Any]) -> Mapping[str, Any]:
        if error is not None:
            raise error
        if payload is None:
            return _research_payload(str(opportunity["opportunity_id"]))
        return payload

    return source


def _verification_source(
    payload: Any = None,
    *,
    error: Exception | None = None,
) -> Callable[[Mapping[str, Any]], Any]:
    def source(opportunity: Mapping[str, Any]) -> Any:
        if error is not None:
            raise error
        if payload is None:
            return _verification_payload(str(opportunity["opportunity_id"]))
        return payload

    return source


def _run(
    tmp_path: Path,
    run_id: str,
    *,
    research: Callable[[Mapping[str, Any]], Mapping[str, Any]],
    verification: Callable[[Mapping[str, Any]], Any],
    optional: set[str] | None = None,
    raw: Mapping[str, Any] | None = None,
) -> Any:
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(tmp_path / f"opp-{run_id}.json"),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / f"checkpoint-{run_id}.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / f"ledger-{run_id}.json"),
        research_adapter=build_research_adapter(research),
        verification_adapter=build_url_verification_adapter(verification),
        optional_verification_opportunities=optional or set(),
    )
    listing = dict(raw or _opportunity())
    listing["description"] = ""
    return run_pipeline(
        run_id=run_id,
        raw_listings=[listing],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        dependencies=dependencies,
        l2_handler=lambda opportunity, l1: {
            "outcome": "RETAIN",
            "evidence": {"basis": "test"},
        },
        evaluation_handler=lambda opportunity, *, stage, prior=None: {
            "technical_alignment": "Strong",
            "experience_eligibility": "Strong",
            "overall_suitability": "Strong Match",
            "recommendation": "Recommended",
            "confidence": "High",
            "experience_flexibility": "Confirmed Flexible",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
            "reason_codes": [],
            "evidence": {"basis": "test", "stage": stage},
        },
    )


def test_research_adapter_normalizes_valid_evidence() -> None:
    record = build_research_evidence(
        _opportunity(),
        _research_source(),
        triggers=["experience_or_technical_gap"],
    )

    assert record["employer"] == "Acme"
    assert record["employer_attribution"] == "Direct employer"
    assert record["employer_flexibility_evidence"] == "Explicit"
    assert record["experience_alternatives_evidence"] == "Equivalent accepted"
    assert record["sources"] == ["https://acme.example/careers"]
    assert record["findings"]["source_details"][0]["title"] == "Acme careers"
    assert record["findings"]["limitations"] == ["Role scope was not listed."]
    assert record["status"] == "completed"


def test_research_adapter_returns_empty_without_triggers() -> None:
    assert build_research_evidence(_opportunity(), _research_source()) == {}


def test_research_adapter_rejects_missing_and_malformed_evidence() -> None:
    with pytest.raises(ResearchAdapterError, match="summary"):
        build_research_evidence(
            _opportunity(),
            _research_source({}),
            triggers=["missing_description"],
        )

    with pytest.raises(ResearchAdapterError, match="sources or explicitly"):
        build_research_evidence(
            _opportunity(),
            _research_source({"summary": "Acme was reviewed."}),
            triggers=["missing_description"],
        )

    with pytest.raises(ResearchAdapterError, match="invalid employer_flexibility"):
        build_research_evidence(
            _opportunity(),
            _research_source(
                {
                    "findings": {
                        "summary": "Acme was reviewed.",
                        "sources": ["https://acme.example"],
                        "employer_flexibility_evidence": "Maybe",
                    }
                }
            ),
            triggers=["missing_description"],
        )

    with pytest.raises(ResearchAdapterError, match="does not match"):
        build_research_evidence(
            _opportunity(),
            _research_source(_research_payload("opp_other")),
            triggers=["missing_description"],
        )


def test_research_adapter_retries_transient_errors_only() -> None:
    calls: list[str] = []

    def source(opportunity: Mapping[str, Any]) -> Mapping[str, Any]:
        calls.append("call")
        if len(calls) == 1:
            raise TimeoutError("temporary")
        return _research_payload()

    sleeps: list[float] = []
    record = build_research_evidence(
        _opportunity(),
        source,
        triggers=["missing_description"],
        max_attempts=3,
        initial_delay=0.25,
        sleep=sleeps.append,
    )

    assert len(calls) == 2
    assert sleeps == [0.25]
    assert record["employer"] == "Acme"

    malformed_calls: list[str] = []

    def malformed(opportunity: Mapping[str, Any]) -> Mapping[str, Any]:
        malformed_calls.append("call")
        return {}

    with pytest.raises(ResearchAdapterError):
        build_research_evidence(
            _opportunity(),
            malformed,
            triggers=["missing_description"],
            max_attempts=3,
            sleep=sleeps.append,
        )
    assert len(malformed_calls) == 1
    assert sleeps == [0.25]


def test_url_adapter_normalizes_three_independent_attempts() -> None:
    attempts = build_url_verification_attempts(
        _opportunity(),
        _verification_source(),
    )
    verification = build_url_verification(_opportunity(), attempts)

    assert verification.accessibility == "reachable"
    assert verification.listing_activity == "active"
    assert verification.application_destination == "verified_accepting"
    assert len(attempts) == 3


def test_url_adapter_retries_transient_transport_errors() -> None:
    calls: list[int] = []

    def source(opportunity: Mapping[str, Any]) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("network unavailable")
        return _verification_payload()

    sleeps: list[float] = []
    attempts = build_url_verification_attempts(
        _opportunity(),
        source,
        max_attempts=3,
        initial_delay=0.1,
        sleep=sleeps.append,
    )

    assert len(calls) == 2
    assert sleeps == [0.1]
    assert len(attempts) == 3


def test_url_adapter_rejects_malformed_and_uncorrelated_evidence() -> None:
    with pytest.raises(URLVerificationAdapterError, match="invalid dimension"):
        build_url_verification_attempts(
            _opportunity(),
            _verification_source(
                [
                    {
                        "dimension": "listing_status",
                        "attempted": True,
                        "outcome": "active",
                    }
                ]
            ),
        )

    with pytest.raises(URLVerificationAdapterError, match="duplicate"):
        build_url_verification_attempts(
            _opportunity(),
            _verification_source(
                [
                    {"dimension": "accessibility", "attempted": True, "outcome": "reachable"},
                    {"dimension": "accessibility", "attempted": True, "outcome": "reachable"},
                ]
            ),
        )

    with pytest.raises(URLVerificationAdapterError, match="does not match"):
        build_url_verification_attempts(
            _opportunity(),
            _verification_source(
                [
                    {
                        "opportunity_id": "opp_other",
                        "dimension": "accessibility",
                        "attempted": True,
                        "outcome": "reachable",
                    }
                ]
            ),
        )

    with pytest.raises(URLVerificationAdapterError, match="without a job URL"):
        build_url_verification_attempts(
            _opportunity(canonical_url="", job_url=""),
            _verification_source(_verification_payload()),
        )


def test_url_adapter_returns_no_attempts_for_empty_source() -> None:
    assert build_url_verification_attempts(_opportunity(), _verification_source([])) == []


def test_pipeline_uses_research_and_verification_adapters(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        "run-adapters-success",
        research=_research_source(),
        verification=_verification_source(),
    )

    assert result.status == "Completed"
    assert result.stages["research_verification"] == "completed"
    assert len(result.evaluations) == 2
    assert result.tracker_rows[0][18] == (
        "Acme states that equivalent experience is accepted."
    )
    assert result.tracker_rows[0][19] == "https://acme.example/careers"
    assert "verified" in result.tracker_rows[0][11]


def test_pipeline_partial_then_recovers_with_adapter(tmp_path: Path) -> None:
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(
            tmp_path / "opp-recovery.json"
        ),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint-recovery.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "ledger-recovery.json"),
        research_adapter=build_research_adapter(
            _research_source(error=RuntimeError("research unavailable"))
        ),
        verification_adapter=build_url_verification_adapter(
            _verification_source()
        ),
    )
    first = run_pipeline(
        run_id="run-recovery",
        raw_listings=[_opportunity(description="")],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        dependencies=dependencies,
        l2_handler=lambda opportunity, l1: {
            "outcome": "RETAIN",
            "evidence": {"basis": "test"},
        },
        evaluation_handler=lambda opportunity, *, stage, prior=None: {
            "technical_alignment": "Strong",
            "experience_eligibility": "Strong",
            "overall_suitability": "Strong Match",
            "recommendation": "Recommended",
            "confidence": "High",
            "experience_flexibility": "Confirmed Flexible",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
            "reason_codes": [],
            "evidence": {"basis": "test", "stage": stage},
        },
    )

    assert first.status == "Partial"
    assert any("employer research adapter failed" in error for error in first.errors)
    assert first.coverage["retain_missing_final_evaluation"]

    recovered = replace(
        dependencies,
        research_adapter=build_research_adapter(_research_source()),
    )
    second = run_pipeline(
        run_id="run-recovery",
        raw_listings=[_opportunity(description="")],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        dependencies=recovered,
        l2_handler=lambda opportunity, l1: {
            "outcome": "RETAIN",
            "evidence": {"basis": "test"},
        },
        evaluation_handler=lambda opportunity, *, stage, prior=None: {
            "technical_alignment": "Strong",
            "experience_eligibility": "Strong",
            "overall_suitability": "Strong Match",
            "recommendation": "Recommended",
            "confidence": "High",
            "experience_flexibility": "Confirmed Flexible",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
            "reason_codes": [],
            "evidence": {"basis": "test", "stage": stage},
        },
    )

    assert second.status == "Completed"
    assert len(second.evaluations) == 2


def test_pipeline_optional_verification_failure_records_omission_and_completes(
    tmp_path: Path,
) -> None:
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(
            tmp_path / "opp-optional.json"
        ),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint-optional.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "ledger-optional.json"),
        research_adapter=build_research_adapter(_research_source()),
        verification_adapter=build_url_verification_adapter(
            _verification_source(error=RuntimeError("verification unavailable"))
        ),
    )
    first = run_pipeline(
        run_id="run-optional",
        raw_listings=[_opportunity(description="")],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        dependencies=dependencies,
        l2_handler=lambda opportunity, l1: {
            "outcome": "RETAIN",
            "evidence": {"basis": "test"},
        },
        evaluation_handler=lambda opportunity, *, stage, prior=None: {
            "technical_alignment": "Strong",
            "experience_eligibility": "Strong",
            "overall_suitability": "Strong Match",
            "recommendation": "Recommended",
            "confidence": "High",
            "experience_flexibility": "Confirmed Flexible",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
            "reason_codes": [],
            "evidence": {"basis": "test", "stage": stage},
        },
    )
    assert first.status == "Partial"
    opportunity_id = first.evaluations[0]["opportunity_id"]

    optional = replace(
        dependencies,
        optional_verification_opportunities={opportunity_id},
        verification_adapter=build_url_verification_adapter(
            _verification_source(error=RuntimeError("still unavailable"))
        ),
    )
    second = run_pipeline(
        run_id="run-optional",
        raw_listings=[{**_opportunity(description=""), "linked_opportunity_id": opportunity_id}],
        candidate={"schema_version": 1},
        preferences={},
        manifest="references/manifest.yaml",
        dependencies=optional,
        l2_handler=lambda opportunity, l1: {
            "outcome": "RETAIN",
            "evidence": {"basis": "test"},
        },
        evaluation_handler=lambda opportunity, *, stage, prior=None: {
            "technical_alignment": "Strong",
            "experience_eligibility": "Strong",
            "overall_suitability": "Strong Match",
            "recommendation": "Recommended",
            "confidence": "High",
            "experience_flexibility": "Confirmed Flexible",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
            "reason_codes": [],
            "evidence": {"basis": "test", "stage": stage},
        },
    )

    assert second.status == "Completed"
    assert any("optional URL verification adapter failed" in error for error in second.errors)
    assert second.tracker_rows[0][11] == "not_checked"


def _runner_research(opportunity: Mapping[str, Any]) -> Mapping[str, Any]:
    return build_research_evidence(opportunity, _research_source())


def _runner_verification(
    opportunity: Mapping[str, Any],
) -> list[URLAttempt | Mapping[str, Any]]:
    return build_url_verification_attempts(opportunity, _verification_source())


def test_runner_builds_research_and_verification_adapters_from_specs(
    tmp_path: Path,
) -> None:
    import scripts.jobquest_run as runner_module
    from scripts.jobquest_run import run_request

    candidate = tmp_path / "candidate.yaml"
    candidate.write_text("schema_version: 1\ncandidate:\n  name: Test\n", encoding="utf-8")
    preferences = tmp_path / "preferences.yaml"
    preferences.write_text(
        "schema_version: 1\njob_search:\n  target_roles: [Engineer]\n",
        encoding="utf-8",
    )
    raw = {
        "source_id": "jooble",
        "source_job_id": "1",
        "job_url": "https://example.com/jobs/1",
        "canonical_url": "https://example.com/jobs/1",
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "",
        "employment_type": "Full-time",
    }
    dependencies = PipelineDependencies(
        opportunity_repository=JsonOpportunityRepository(tmp_path / "opp-runner.json"),
        run_checkpoint_repository=JsonRunCheckpointRepository(
            tmp_path / "checkpoint-runner.json"
        ),
        ledger=JsonLLMCallLedger(tmp_path / "ledger-runner.json"),
    )
    output, exit_code = run_request(
        {
            "schema_version": 1,
            "run_id": "run-runner-adapters",
            "candidate_path": str(candidate),
            "preferences_path": str(preferences),
            "manifest": "references/manifest.yaml",
            "raw_listings": [raw],
            "research_adapter": f"{__name__}:_runner_research",
            "verification_adapter": f"{__name__}:_runner_verification",
        },
        dependencies=dependencies,
        l2_handler=lambda opportunity, l1: {
            "outcome": "RETAIN",
            "evidence": {"basis": "test"},
        },
        evaluation_handler=lambda opportunity, *, stage, prior=None: {
            "technical_alignment": "Strong",
            "experience_eligibility": "Strong",
            "overall_suitability": "Strong Match",
            "recommendation": "Recommended",
            "confidence": "High",
            "experience_flexibility": "Confirmed Flexible",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
            "reason_codes": [],
            "evidence": {"basis": "test", "stage": stage},
        },
    )

    assert exit_code == 0, output
    assert output["status"] == "Completed"
    assert output["result"]["tracker_rows"][0][18] == (
        "Acme states that equivalent experience is accepted."
    )
