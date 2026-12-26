"""Focused tests for Employer Intelligence persistence wiring."""

from __future__ import annotations

import pytest

from scripts import employer_intelligence, jobquest_cli
from scripts.research_verification_adapters import ResearchAdapterError


_OPPORTUNITY = {
    "opportunity_id": "opp_test",
    "company": "Example Corp",
    "job_title": "Full Stack Engineer",
    "canonical_url": "https://example.com/jobs/1",
}


def _valid_research() -> dict:
    return {
        "opportunity_id": "opp_test",
        "employer": "Example Corp",
        "employer_attribution": "Direct employer",
        "company_website": "https://example.com",
        "website_reviewed": True,
        "role_information": "Full Stack Engineer, example role.",
        "job_description_available": True,
        "summary": "Official example employer page reviewed.",
        "sources": [
            {
                "url": "https://example.com/careers",
                "title": "Example Corp Careers",
                "source_type": "Official employer careers page",
                "accessed_at": "2026-12-22",
                "notes": "Role page reviewed.",
            }
        ],
        "limitations": ["No application or close date verified."],
        "employer_flexibility_evidence": "Unclear",
        "experience_alternatives_evidence": "Unclear",
        "contrary": False,
        "uncertainty": "No explicit alternative-experience statement.",
        "role_match": "Employer-level evidence.",
        "research_scope": "Focused employer and role research.",
    }


def test_employer_intelligence_operation_registered_and_dispatched(monkeypatch) -> None:
    calls: list[dict] = []

    def fake_persist(payload: dict) -> dict:
        calls.append(payload)
        return {"ok": True, "run_id": "run_test", "count": 1, "records": []}

    monkeypatch.setattr(
        jobquest_cli.employer_intelligence,
        "persist_employer_intelligence",
        fake_persist,
    )

    assert "employer_intelligence.persist" in jobquest_cli.SUPPORTED_OPERATIONS
    result, exit_code = jobquest_cli.handle_request(
        {
            "version": 1,
            "operation": "employer_intelligence.persist",
            "payload": {"run_id": "run_test", "research": [{}]},
        }
    )

    assert exit_code == 0
    assert result["ok"] is True
    assert result["result"]["count"] == 1
    assert calls == [{"run_id": "run_test", "research": [{}]}]


def test_employer_intelligence_normalization_preserves_source_metadata() -> None:
    record = employer_intelligence._enrich_record(
        _OPPORTUNITY,
        _valid_research(),
    )

    assert record["employer"] == "Example Corp"
    assert record["findings"]["source_details"][0]["accessed_at"] == "2026-12-22"
    assert record["findings"]["uncertainty"] == (
        "No explicit alternative-experience statement."
    )
    assert record["research_metadata"]["source_count"] == 1
    assert "No application or close date verified." in record["limitations"]


def test_employer_intelligence_does_not_invent_source_access_time() -> None:
    research = _valid_research()
    research["sources"] = [{"url": "https://example.com/careers", "title": "Careers"}]
    research.pop("research_accessed_at", None)

    record = employer_intelligence._enrich_record(_OPPORTUNITY, research)

    assert "accessed_at" not in record["findings"]["source_details"][0]
    assert record["research_metadata"]["accessed_at"] in (None, "")
    assert record["research_metadata"]["prepared_at"]


def test_employer_intelligence_preserves_research_window_without_faking_source_access() -> None:
    research = _valid_research()
    research["sources"] = [{"url": "https://example.com/careers", "title": "Careers"}]
    research["research_started_at"] = "2026-12-24T15:31:47.406321+00:00"
    research["research_completed_at"] = "2026-12-24T15:31:55.143179+00:00"
    research.pop("research_accessed_at", None)

    record = employer_intelligence._enrich_record(_OPPORTUNITY, research)
    metadata = record["research_metadata"]

    assert metadata["research_started_at"] == research["research_started_at"]
    assert metadata["research_completed_at"] == research["research_completed_at"]
    assert metadata["accessed_at"] is None


def test_employer_intelligence_rejects_uncorrelated_research() -> None:
    raw = _valid_research()
    raw["opportunity_id"] = "opp_other"

    with pytest.raises(ResearchAdapterError):
        employer_intelligence._enrich_record(_OPPORTUNITY, raw)