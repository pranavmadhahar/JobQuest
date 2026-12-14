"""Offline identity scenarios from frozen plan §13.2."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from scripts.opportunity_repository import (
    InMemoryOpportunityRepository,
    JsonOpportunityRepository,
)
from scripts.normalization import (
    closure_reason_valid,
    normalize_raw_listing,
)


def _repo_with_opportunity(
    opportunity_id: str,
    *,
    title: str,
    company: str,
    location: str,
    description: str,
    url: str | None = None,
    posting_id: str | None = None,
) -> InMemoryOpportunityRepository:
    repository = InMemoryOpportunityRepository()
    repository.upsert_opportunity(
        {
            "opportunity_id": opportunity_id,
            "job_title": title,
            "company": company,
            "location": location,
            "description": description,
            "canonical_url": url or "",
        }
    )
    if url:
        repository.add_alias(opportunity_id, "canonical_url", url)
    if posting_id:
        repository.add_alias(opportunity_id, "source_posting_id", posting_id)
    return repository


def _resolve(
    repository: InMemoryOpportunityRepository,
    *,
    title: str,
    company: str,
    location: str,
    description: str,
    url: str | None = None,
    posting_id: str | None = None,
    ingest_key: str = "ingest_1",
) -> tuple[dict[str, Any], Any]:
    raw = {
        "raw_listing_id": "",
        "ingest_key": ingest_key,
        "source_id": "test",
        "source_posting_id": posting_id or "",
        "canonical_url": url or "",
        "job_title": title,
        "company": company,
        "location": location,
        "description": description,
        "identity_status": "unidentified",
        "linked_opportunity_id": "",
        "first_seen_at": "2026-01-01T00:00:00Z",
        "last_seen_at": "2026-01-01T00:00:00Z",
    }
    raw = repository.upsert_raw_listing(raw)
    return raw, repository.resolve_raw_listing(raw["raw_listing_id"])


def test_canonical_url_variants_link_to_one_opportunity() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/1",
    )
    raw, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://EXAMPLE.com/jobs/1/?utm_source=test#frag",
        ingest_key="ingest_variants",
    )
    assert decision.status == "linked"
    assert decision.opportunity_id == "opp_1"
    assert raw["identity_status"] == "linked"
    assert repository.coverage_counts()["linked"] == 1


def test_source_posting_id_links_across_pages() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        posting_id="ABC-123",
    )
    raw, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        posting_id="abc-123",
        ingest_key="ingest_posting",
    )
    assert decision.status == "linked"
    assert decision.opportunity_id == "opp_1"
    assert raw["identity_status"] == "linked"


def test_combined_key_with_compatible_description_links() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Build Python services.",
    )
    _, decision = _resolve(
        repository,
        title="engineer",
        company="acme",
        location="remote",
        description="build python services",
        ingest_key="ingest_combined",
    )
    assert decision.status == "linked"
    assert decision.opportunity_id == "opp_1"


def test_combined_key_with_materially_different_description_is_ambiguous() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Build Python backend services for payments.",
    )
    raw, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Teach violin students how to practice scales.",
        ingest_key="ingest_conflicting_description",
    )
    assert decision.status == "ambiguous"
    assert decision.candidates == ["opp_1"]
    assert raw["identity_status"] == "ambiguous"
    assert raw["linked_opportunity_id"] == ""
    assert repository.coverage_counts()["open_identity_reviews"] == 1


def test_different_title_company_location_with_same_url_is_ambiguous() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/shared",
    )
    raw, decision = _resolve(
        repository,
        title="Designer",
        company="Globex",
        location="Austin",
        description="Design systems",
        url="https://example.com/jobs/shared",
        ingest_key="ingest_same_url",
    )
    assert decision.status == "ambiguous"
    assert raw["identity_status"] == "ambiguous"
    assert raw["linked_opportunity_id"] == ""
    assert repository.coverage_counts()["open_identity_reviews"] == 1


def test_url_and_posting_id_conflict_is_ambiguous() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/one",
        posting_id="111",
    )
    raw, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/two",
        posting_id="222",
        ingest_key="ingest_conflict",
    )
    assert decision.status == "ambiguous"
    assert raw["identity_status"] == "ambiguous"
    assert repository.coverage_counts()["open_identity_reviews"] == 1


def test_ambiguous_near_duplicate_is_not_merged() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Backend payments role.",
    )
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_2",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Frontend analytics role.",
        }
    )
    _, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Platform reliability role.",
        ingest_key="ingest_near_duplicate",
    )
    assert decision.status == "ambiguous"
    assert set(decision.candidates) == {"opp_1", "opp_2"}
    assert repository.coverage_counts()["open_identity_reviews"] == 1


def test_unidentified_record_is_visible_and_not_linked() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
    )
    raw, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="",
        description="Python role",
        ingest_key="ingest_unidentified",
    )
    assert decision.status == "unidentified"
    assert raw["identity_status"] == "unidentified"
    assert raw["linked_opportunity_id"] == ""
    counts = repository.coverage_counts()
    assert counts["unidentified"] == 1
    assert counts["ambiguous"] == 0


def test_missing_url_with_posting_id_links() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        posting_id="posting-9",
    )
    _, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        posting_id="posting-9",
        ingest_key="ingest_posting_only",
    )
    assert decision.status == "linked"
    assert decision.opportunity_id == "opp_1"


def test_missing_posting_id_with_url_links() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/9",
    )
    _, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/9",
        ingest_key="ingest_url_only",
    )
    assert decision.status == "linked"
    assert decision.opportunity_id == "opp_1"


def test_valid_closure_clears_material_unresolved_identity() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Backend payments role.",
    )
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_2",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Frontend analytics role.",
        }
    )
    raw, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Platform reliability role.",
        ingest_key="ingest-close",
    )
    assert decision.status == "ambiguous"
    counts = repository.coverage_counts()
    assert counts["open_identity_reviews"] == 1
    assert counts["material_unresolved_identity"] is True

    repository.close_identity_review(
        decision.review_id,
        "confirmed_irrelevant",
        evidence={"basis": "manual review"},
    )
    counts = repository.coverage_counts()
    assert counts["open_identity_reviews"] == 0
    assert counts["closed_identity_reviews"] == 1
    assert counts["material_unresolved_identity"] is False


def test_invalid_closure_is_rejected() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Backend payments role.",
    )
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_2",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Frontend analytics role.",
        }
    )
    _, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Platform reliability role.",
        ingest_key="ingest-invalid-close",
    )
    try:
        repository.close_identity_review(decision.review_id, "maybe_duplicate")
    except Exception as exc:
        assert "invalid closure reason" in str(exc)
    else:
        raise AssertionError("invalid closure reason was accepted")


def test_closure_reasons_are_validated() -> None:
    for reason in (
        "confirmed_duplicate",
        "confirmed_irrelevant",
        "invalid_record",
        "withdrawn",
    ):
        assert closure_reason_valid(reason) is True
    assert closure_reason_valid("maybe_duplicate") is False


def test_raw_upsert_retry_reuses_existing_listing() -> None:
    repository = InMemoryOpportunityRepository()
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_1",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Python role",
            "canonical_url": "https://example.com/jobs/1",
        }
    )
    repository.add_alias("opp_1", "source_posting_id", "retry-linked")
    raw = {
        "raw_listing_id": "",
        "ingest_key": "posting:test:retry-linked",
        "source_id": "test",
        "source_posting_id": "retry-linked",
        "canonical_url": "https://example.com/jobs/1",
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "Python role",
    }
    first = repository.upsert_raw_listing(raw)
    decision = repository.resolve_raw_listing(first["raw_listing_id"])
    assert decision.status == "linked"

    retry = dict(raw)
    retry["raw_listing_id"] = "raw_should_not_create_duplicate"
    retry["identity_status"] = "unidentified"
    retry["linked_opportunity_id"] = ""
    updated = repository.upsert_raw_listing(retry)

    assert updated["raw_listing_id"] == first["raw_listing_id"]
    assert len(repository.raw_listings) == 1
    assert updated["identity_status"] == "linked"
    assert updated["linked_opportunity_id"] == "opp_1"
    assert repository.coverage_counts()["linked"] == 1


def test_raw_upsert_retry_preserves_ambiguous_identity_and_open_review() -> None:
    repository = InMemoryOpportunityRepository()
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_1",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Backend payments role.",
        }
    )
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_2",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Frontend analytics role.",
        }
    )
    raw = {
        "raw_listing_id": "",
        "ingest_key": "posting:test:retry-ambiguous",
        "source_id": "test",
        "source_posting_id": "retry-ambiguous",
        "canonical_url": "",
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "Platform reliability role.",
    }
    first = repository.upsert_raw_listing(raw)
    decision = repository.resolve_raw_listing(first["raw_listing_id"])
    assert decision.status == "ambiguous"
    old_review_id = decision.review_id

    retry = dict(raw)
    retry["raw_listing_id"] = "raw_should_not_create_duplicate"
    retry["identity_status"] = "unidentified"
    retry["linked_opportunity_id"] = ""
    updated = repository.upsert_raw_listing(retry)

    assert updated["raw_listing_id"] == first["raw_listing_id"]
    assert len(repository.raw_listings) == 1
    assert updated["identity_status"] == "ambiguous"
    assert updated["linked_opportunity_id"] == ""
    counts = repository.coverage_counts()
    assert counts["ambiguous"] == 1
    assert counts["open_identity_reviews"] == 1
    assert counts["material_unresolved_identity"] is True
    persisted_review = next(
        review
        for review in repository.identity_reviews
        if review["review_id"] == old_review_id
    )
    assert persisted_review["raw_listing_id"] == first["raw_listing_id"]
    assert persisted_review["status"] == "open"


def test_url_match_with_unknown_posting_id_is_ambiguous() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/1",
    )
    _, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/1",
        posting_id="UNKNOWN",
        ingest_key="ingest_partial_url",
    )
    assert decision.status == "ambiguous"
    assert "opp_1" in decision.candidates


def test_posting_id_match_with_unknown_url_is_ambiguous() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        posting_id="ABC-123",
    )
    _, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/unknown",
        posting_id="abc-123",
        ingest_key="ingest_partial_posting",
    )
    assert decision.status == "ambiguous"
    assert "opp_1" in decision.candidates


def test_url_and_posting_id_consistent_match_links() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/1",
        posting_id="ABC-123",
    )
    _, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://EXAMPLE.com/jobs/1/?utm_source=test#frag",
        posting_id="abc-123",
        ingest_key="ingest_consistent",
    )
    assert decision.status == "linked"
    assert decision.opportunity_id == "opp_1"


def test_url_and_posting_id_matching_different_opportunities_is_ambiguous() -> None:
    repository = _repo_with_opportunity(
        "opp_1",
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/one",
        posting_id="111",
    )
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_2",
            "job_title": "Designer",
            "company": "Globex",
            "location": "Austin",
            "description": "Design systems",
            "canonical_url": "https://example.com/jobs/two",
        }
    )
    repository.add_alias("opp_2", "source_posting_id", "222")
    _, decision = _resolve(
        repository,
        title="Engineer",
        company="Acme",
        location="Remote",
        description="Python role",
        url="https://example.com/jobs/one",
        posting_id="222",
        ingest_key="ingest_mismatch",
    )
    assert decision.status == "ambiguous"
    assert set(decision.candidates) == {"opp_1", "opp_2"}


def test_empty_job_title_falls_back_to_title() -> None:
    normalized = normalize_raw_listing(
        {
            "job_title": "",
            "title": "Engineer",
            "company": "Acme",
            "url": "https://example.com/jobs/1",
        }
    )
    assert normalized["job_title"] == "Engineer"


def test_empty_job_url_falls_back_to_url() -> None:
    normalized = normalize_raw_listing(
        {
            "job_title": "Engineer",
            "company": "Acme",
            "job_url": "",
            "url": "https://example.com/jobs/1",
        }
    )
    assert normalized["canonical_url"] == "https://example.com/jobs/1"


def test_json_reload_restores_review_counter(tmp_path) -> None:
    path = tmp_path / "opportunities.json"
    repository = JsonOpportunityRepository(path)
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_1",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Backend payments role.",
        }
    )
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_2",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Frontend analytics role.",
        }
    )
    first_raw = repository.upsert_raw_listing(
        {
            "raw_listing_id": "",
            "ingest_key": "posting:test:reload-review-1",
            "source_id": "test",
            "source_posting_id": "reload-review-1",
            "canonical_url": "",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Platform reliability role.",
        }
    )
    first_decision = repository.resolve_raw_listing(first_raw["raw_listing_id"])
    assert first_decision.status == "ambiguous"
    old_review_id = first_decision.review_id

    reloaded = JsonOpportunityRepository(path)
    second_raw = reloaded.upsert_raw_listing(
        {
            "raw_listing_id": "",
            "ingest_key": "posting:test:reload-review-2",
            "source_id": "test",
            "source_posting_id": "reload-review-2",
            "canonical_url": "",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Data entry specialist.",
        }
    )
    second_decision = reloaded.resolve_raw_listing(second_raw["raw_listing_id"])
    assert second_decision.status == "ambiguous"
    assert second_decision.review_id != old_review_id
    assert reloaded.coverage_counts()["open_identity_reviews"] == 2


def test_json_reload_restores_alias_counter(tmp_path) -> None:
    path = tmp_path / "opportunities.json"
    repository = JsonOpportunityRepository(path)
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_1",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Python role",
            "canonical_url": "https://example.com/jobs/1",
        }
    )
    old_alias_ids = {
        alias["alias_id"]
        for alias in repository.get_opportunity("opp_1")["aliases"]
    }

    reloaded = JsonOpportunityRepository(path)
    reloaded.add_alias("opp_1", "source_posting_id", "reload-posting")
    aliases = reloaded.get_opportunity("opp_1")["aliases"]
    new_alias = next(
        alias for alias in aliases if alias["alias_value"] == "reload-posting"
    )
    assert new_alias["alias_id"] not in old_alias_ids
    assert len({alias["alias_id"] for alias in aliases}) == len(aliases)


def test_closure_uses_consistent_resolution_timestamp() -> None:
    repository = InMemoryOpportunityRepository()
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_1",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Backend payments role.",
        }
    )
    repository.upsert_opportunity(
        {
            "opportunity_id": "opp_2",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Frontend analytics role.",
        }
    )
    raw_record = repository.upsert_raw_listing(
        {
            "raw_listing_id": "",
            "ingest_key": "posting:test:timestamp",
            "source_id": "test",
            "source_posting_id": "timestamp",
            "canonical_url": "",
            "job_title": "Engineer",
            "company": "Acme",
            "location": "Remote",
            "description": "Platform reliability role.",
        }
    )
    decision = repository.resolve_raw_listing(raw_record["raw_listing_id"])
    assert decision.status == "ambiguous"

    before = datetime.now(timezone.utc)
    review = repository.close_identity_review(
        decision.review_id,
        "confirmed_irrelevant",
        evidence={"basis": "manual review"},
    )
    after = datetime.now(timezone.utc)

    persisted = next(
        item
        for item in repository.identity_reviews
        if item["review_id"] == decision.review_id
    )
    assert review["resolved_at"] == persisted["resolved_at"]
    assert review["resolved_at"] != "2026-12-11T00:00:00Z"
    resolved_at = datetime.fromisoformat(
        review["resolved_at"].replace("Z", "+00:00")
    )
    assert resolved_at.tzinfo is not None
    assert before - timedelta(seconds=5) <= resolved_at <= after + timedelta(
        seconds=5
    )
