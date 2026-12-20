"""Commit 5: duplicate provenance, ambiguous identity, and missing company."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from scripts.opportunity_repository import JsonOpportunityRepository
from tests.commit5_support import (
    finalize,
    l2_defer,
    payload,
    prepare,
    raw,
    raw_without_identity,
    repository,
    status,
    submit,
)


def _seed_ambiguous_candidates() -> None:
    repository = JsonOpportunityRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "opportunities.json"
    )
    for index in range(2):
        opportunity_id = f"ambiguous-candidate-{index}"
        repository.upsert_opportunity(
            {
                "opportunity_id": opportunity_id,
                "job_title": "Ambiguous Engineer",
                "company": "Ambiguous Co",
                "location": "Remote",
                "description": "Python FastAPI PostgreSQL",
                "canonical_url": (
                    f"https://example.com/existing/ambiguous/{index}"
                ),
            }
        )
        repository.add_alias(
            opportunity_id,
            "canonical_url",
            f"https://example.com/existing/ambiguous/{index}",
        )


def _submission(opportunity_id: str, l2: dict[str, Any]) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "l2": l2,
        "preliminary": None,
        "final": None,
        "correction_attempt": 0,
    }


def test_deduplication_provenance_and_ambiguous_identity_block_completion() -> None:
    _seed_ambiguous_candidates()
    run_id = "commit5-dedup-provenance"

    duplicate_first = raw(
        "dup-1", title="Duplicate Engineer", company="Dup Co"
    )
    duplicate_second = dict(duplicate_first)
    duplicate_second["source_id"] = "another-source"
    ambiguous = raw_without_identity(
        "Ambiguous Engineer", "Ambiguous Co"
    )
    valid = raw("valid-1", title="Valid Engineer", company="Valid Co")

    payload_data = payload(
        run_id, [duplicate_first, duplicate_second, ambiguous, valid]
    )
    prepared = prepare(payload_data)
    assert prepared["ok"], prepared.get("error")

    scope = prepared["scope"]
    assert scope["raw_record_count"] == 4
    assert scope["unique_opportunity_count"] == 2
    assert scope["duplicate_raw_listing_count"] == 1
    assert scope["unresolved_identity_count"] == 1
    assert prepared["counts"]["total_work_items"] == 3
    assert prepared["counts"]["remaining_work_items"] == 3
    assert prepared["counts"]["terminal_assessments"] == 0

    l2_items = [
        item
        for item in prepared["work_items"]
        if item["stage"] == "L2"
    ]
    identity_items = [
        item
        for item in prepared["work_items"]
        if item["stage"] == "IDENTITY_RECONCILIATION"
    ]
    assert len(l2_items) == 2
    assert len(identity_items) == 1

    duplicate_item = next(
        item
        for item in l2_items
        if len(item["raw_listing_ids"]) == 2
    )
    assert len(duplicate_item["raw_listing_ids"]) == 2
    assert set(duplicate_item["raw_listing_ids"]).issubset(
        set(scope["raw_listing_ids"])
    )
    assert all(
        len(item["raw_listing_ids"]) == 1
        for item in l2_items
        if item is not duplicate_item
    )

    identity_item = identity_items[0]
    ambiguous_raw_id = identity_item["raw_listing_ids"][0]
    assert len(ambiguous_raw_id) > 0
    assert len(identity_item["candidate_opportunity_ids"]) >= 3
    assert not [
        item
        for item in l2_items
        if identity_item["raw_listing_ids"][0] in item["raw_listing_ids"]
    ]

    l2_ids = [item["opportunity_id"] for item in l2_items]
    submitted = submit(
        payload_data,
        [
            _submission(
                l2_ids[0],
                l2_defer(
                    l2_ids[0],
                    missing=("duplicate source details",),
                    evidence={"basis": "synthetic_dedup"},
                ),
            ),
            _submission(
                l2_ids[1],
                l2_defer(
                    l2_ids[1],
                    missing=("valid company details",),
                    evidence={"basis": "synthetic_valid"},
                ),
            ),
        ],
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["counts"]["terminal_assessments"] == 2
    assert submitted["counts"]["remaining_assessments"] == 1
    # One ambiguous raw now yields one unresolved identity work item; the
    # duplicate identity item produced by the old resubmit path is gone.
    assert submitted["counts"]["remaining_work_items"] == 1
    assert submitted["counts"]["unresolved_identity_work_items"] == 1

    items = repository().list_work_items(run_id)
    assert len(items) == 3
    assessed_l2 = [
        item
        for item in items
        if item.stage == "L2" and item.status == "ASSESSED"
    ]
    assert len(assessed_l2) == 2
    duplicate_assessed = next(
        item
        for item in assessed_l2
        if len(item.raw_listing_ids) == 2
    )
    assert len(duplicate_assessed.raw_listing_ids) == 2
    identity_items_after = [
        item for item in items if item.stage == "IDENTITY_RECONCILIATION"
    ]
    assert len(identity_items_after) == 1
    assert all(
        item.status == "UNRESOLVED_IDENTITY"
        for item in identity_items_after
    )
    assert any(
        ambiguous_raw_id in item.raw_listing_ids
        for item in identity_items_after
    )

    current = status(run_id)
    assert current["ok"], current.get("error")
    assert current["counts"]["terminal_assessments"] == 2
    assert current["counts"]["remaining_assessments"] == 1
    assert current["counts"]["remaining_work_items"] == 1
    assert current["counts"]["unresolved_identity_work_items"] == 1
    provisional_id = identity_items_after[0].opportunity_id
    assert current["counts"]["remaining_assessment_opportunity_ids"] == [
        provisional_id
    ]
    assert current["counts"]["remaining_assessments"] == len(
        current["counts"]["remaining_assessment_opportunity_ids"]
    )

    rejected = finalize(run_id)
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "identity reconciliation is unresolved" in rejected["error"][
        "message"
    ]


def test_missing_company_is_assessable_instead_of_scope_fatal() -> None:
    run_id = "commit5-missing-company"
    payload_data = payload(
        run_id,
        [
            raw(
                "missing-company",
                title="Missing Company Engineer",
                company="",
                description="Python FastAPI PostgreSQL",
            )
        ],
    )
    prepared = prepare(payload_data)
    assert prepared["ok"], prepared.get("error")
    assert prepared["counts"]["total_work_items"] == 1
    assert prepared["scope"]["unresolved_identity_count"] == 0
    opportunity_id = prepared["scope"]["opportunity_ids"][0]

    submitted = submit(
        payload_data,
        [
            _submission(
                opportunity_id,
                l2_defer(
                    opportunity_id,
                    missing=("company name",),
                    evidence={"basis": "synthetic_missing_company"},
                ),
            )
        ],
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"
    assert submitted["counts"]["terminal_assessments"] == 1

    finalized = finalize(run_id)
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 0,
        "NOT_SUITABLE": 0,
        "INSUFFICIENT_INFORMATION": 1,
    }
    result = repository().current_assessment_result(
        opportunity_id, "candidate", "policy"
    )
    assert result is not None
    assert result.assessment_outcome == "INSUFFICIENT_INFORMATION"
    assert "company name" in result.missing_information
    assert result.evidence["evidence"]["basis"] == "synthetic_missing_company"