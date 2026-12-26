from __future__ import annotations

import hashlib
import json
import pytest

from scripts.assessment_scope import (
    assessment_context_fingerprint,
    persisted_scope_fingerprint,
)
from scripts.assessment_repository import (
    AssessmentRepositoryError,
    InMemoryAssessmentRepository,
    JsonAssessmentRepository,
)
from scripts.assessment_work_items import AssessmentScopeRevision
from scripts.opportunity_repository import InMemoryOpportunityRepository


def test_context_fingerprint_matches_prepared_scope_context_serialization() -> None:
    payload = {
        "candidate": {"name": "Test Candidate", "note": "en-dash –"},
        "preferences": {"evaluation": {"require_evidence": True}},
        "manifest": "/repo/references/manifest.yaml",
        "l1_rules": None,
        "candidate_id": "candidate",
        "policy_id": "policy",
    }
    expected_context = {
        "candidate": payload["candidate"],
        "preferences": payload["preferences"],
        "manifest": payload["manifest"],
        "l1_rules": None,
        "candidate_id": "candidate",
        "policy_id": "policy",
    }
    expected = hashlib.sha256(
        json.dumps(
            expected_context,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()

    assert assessment_context_fingerprint(payload) == expected


def _raw(raw_id: str, description: str = "Original description") -> dict[str, object]:
    return {
        "raw_listing_id": raw_id,
        "source_id": "jooble",
        "source_posting_id": raw_id,
        "canonical_url": f"https://example.test/{raw_id}",
        "job_title": "Full Stack Engineer",
        "company": "Example",
        "location": "Pune",
        "description": description,
        "content_hash": f"hash-{raw_id}-{description}",
        "identity_status": "linked",
        "linked_opportunity_id": f"opp-{raw_id}",
    }


def _source(raw_id: str, *, source_posting_id: str | None = None) -> dict[str, object]:
    return {
        "provenance_id": raw_id,
        "raw_listing_id": raw_id,
        "opportunity_id": f"opp-{raw_id}",
        "source_id": "jooble",
        "source_job_id": source_posting_id or raw_id,
        "source_url": f"https://example.test/{raw_id}",
        "is_primary": True,
        "link_status": "linked",
        "link_evidence": {"method": "source_posting_id_or_url"},
    }


def test_persisted_scope_fingerprint_is_order_independent_and_covers_content_and_provenance() -> None:
    records = [_raw("raw-a"), _raw("raw-b")]
    sources = [_source("raw-a"), _source("raw-b")]

    baseline = persisted_scope_fingerprint(records, sources)

    assert len(baseline) == 64
    assert persisted_scope_fingerprint(list(reversed(records)), list(reversed(sources))) == baseline
    assert persisted_scope_fingerprint([_raw("raw-a", "edited"), records[1]], sources) != baseline
    changed_records = [_raw("raw-a"), records[1]]
    changed_records[0]["source_posting_id"] = "different"
    assert persisted_scope_fingerprint(
        changed_records,
        [_source("raw-a", source_posting_id="different"), sources[1]],
    ) != baseline


def test_scope_raw_readback_returns_existing_rows_and_provenance_without_mutation() -> None:
    repository = InMemoryOpportunityRepository()
    raw = {
        **_raw("raw-a", "persisted description"),
        "ingest_key": "jooble:raw-a",
        "first_seen_at": "2026-12-21T00:00:00Z",
        "last_seen_at": "2026-12-21T00:00:00Z",
    }
    saved_raw = repository.upsert_raw_listing(raw)
    opportunity = {
        "opportunity_id": "opp-raw-a",
        "canonical_url": raw["canonical_url"],
        "job_title": raw["job_title"],
        "company": raw["company"],
        "location": raw["location"],
        "description": raw["description"],
    }
    repository.upsert_opportunity(opportunity)
    repository.add_source(
        saved_raw["raw_listing_id"],
        "opp-raw-a",
        source_id="jooble",
        source_job_id="raw-a",
        source_url=str(raw["canonical_url"]),
        is_primary=True,
        link_status="linked",
        link_evidence={"method": "source_posting_id_or_url"},
    )
    raw_before = dict(repository.raw_listings[saved_raw["raw_listing_id"]])
    sources_before = [dict(item) for item in repository.opportunity_sources]

    assert repository.get_raw_listings([saved_raw["raw_listing_id"]]) == [raw_before]
    assert repository.list_source_provenance([saved_raw["raw_listing_id"]]) == sources_before
    assert repository.raw_listings[saved_raw["raw_listing_id"]] == raw_before
    assert repository.opportunity_sources == sources_before


def test_scope_revision_history_preserves_original_and_activates_successor() -> None:
    repository = InMemoryAssessmentRepository()
    original = AssessmentScopeRevision(
        run_id="controlled-run",
        revision=0,
        revision_kind="ORIGINAL",
        scope_id="old-scope",
        raw_batch_fingerprint="old-raw",
        context_fingerprint="saved-context",
        candidate_id="candidate",
        policy_id="policy",
        raw_listing_ids=["raw-a"],
        opportunity_ids=["opp-a"],
        reason="original prepare",
    )
    successor = AssessmentScopeRevision(
        run_id="controlled-run",
        revision=1,
        revision_kind="CONTINUATION",
        scope_id="new-scope",
        parent_scope_id="old-scope",
        raw_batch_fingerprint="persisted-raw",
        context_fingerprint="saved-context",
        candidate_id="candidate",
        policy_id="policy",
        raw_listing_ids=["raw-a"],
        opportunity_ids=["opp-a"],
        reason="approved persisted-record continuation",
    )
    original_snapshot = original.to_dict()

    repository.append_scope_revision(original)
    repository.append_scope_revision(successor)
    repository.set_active_scope_revision("controlled-run", 0, expected_revision=None)
    repository.set_active_scope_revision("controlled-run", 1, expected_revision=0)

    assert repository.list_scope_revisions("controlled-run") == [original, successor]
    assert repository.get_active_scope_revision("controlled-run") == successor
    assert original.to_dict() == original_snapshot


def test_scope_revision_history_rejects_unapproved_head_advance() -> None:
    repository = InMemoryAssessmentRepository()
    repository.append_scope_revision(
        AssessmentScopeRevision(
            run_id="controlled-run",
            revision=0,
            revision_kind="ORIGINAL",
            scope_id="old-scope",
            raw_batch_fingerprint="old-raw",
            context_fingerprint="saved-context",
            candidate_id="candidate",
            policy_id="policy",
            raw_listing_ids=["raw-a"],
            opportunity_ids=["opp-a"],
            reason="original prepare",
        )
    )
    repository.append_scope_revision(
        AssessmentScopeRevision(
            run_id="controlled-run",
            revision=1,
            revision_kind="CONTINUATION",
            scope_id="new-scope",
            parent_scope_id="old-scope",
            raw_batch_fingerprint="new-raw",
            context_fingerprint="saved-context",
            candidate_id="candidate",
            policy_id="policy",
            raw_listing_ids=["raw-a"],
            opportunity_ids=["opp-a"],
            reason="approved",
        )
    )
    repository.set_active_scope_revision("controlled-run", 0, expected_revision=None)

    with pytest.raises(AssessmentRepositoryError, match="active scope revision changed"):
        repository.set_active_scope_revision("controlled-run", 1, expected_revision=4)


def test_json_scope_revision_history_survives_reload(tmp_path) -> None:
    repository = JsonAssessmentRepository(tmp_path / "assessment.json")
    original = AssessmentScopeRevision(
        run_id="json-run",
        revision=0,
        revision_kind="ORIGINAL",
        scope_id="old-json-scope",
        raw_batch_fingerprint="old-raw",
        context_fingerprint="saved-context",
        candidate_id="candidate",
        policy_id="policy",
        raw_listing_ids=["raw-a"],
        opportunity_ids=["opp-a"],
        scope_snapshot={"scope_id": "old-json-scope"},
        reason="original",
    )
    continuation = AssessmentScopeRevision(
        run_id="json-run",
        revision=1,
        revision_kind="CONTINUATION",
        scope_id="new-json-scope",
        parent_scope_id="old-json-scope",
        raw_batch_fingerprint="persisted-raw",
        context_fingerprint="saved-context",
        candidate_id="candidate",
        policy_id="policy",
        raw_listing_ids=["raw-a"],
        opportunity_ids=["opp-a"],
        reason="approved",
    )
    repository.append_scope_revision(original)
    repository.set_active_scope_revision("json-run", 0, expected_revision=None)
    repository.append_scope_revision(continuation)
    repository.set_active_scope_revision("json-run", 1, expected_revision=0)

    reloaded = JsonAssessmentRepository(tmp_path / "assessment.json")
    assert [item.scope_id for item in reloaded.list_scope_revisions("json-run")] == [
        "old-json-scope",
        "new-json-scope",
    ]
    assert reloaded.get_active_scope_revision("json-run").scope_id == "new-json-scope"


def test_persisted_scope_fingerprint_rejects_missing_or_ambiguous_provenance() -> None:
    import pytest

    with pytest.raises(ValueError, match="one primary linked provenance"):
        persisted_scope_fingerprint([_raw("raw-a")], [])

    with pytest.raises(ValueError, match="raw listing IDs must be unique"):
        persisted_scope_fingerprint([_raw("raw-a"), _raw("raw-a")], [_source("raw-a")])

    with pytest.raises(ValueError, match="exactly one primary"):
        persisted_scope_fingerprint(
            [_raw("raw-a")],
            [_source("raw-a"), _source("raw-a")],
        )
