"""Commit 5: every scoped opportunity is terminal or explicitly unresolved.

These tests use synthetic JSON persistence only. They never call a model,
provider, external service, or production database.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from scripts.assessment_work_items import is_terminal_assessment_result
from scripts.opportunity_repository import JsonOpportunityRepository
from tests.commit5_support import (
    common,
    evaluation,
    finalize,
    ledger,
    l2_defer,
    l2_exclude,
    l2_retain,
    payload,
    prepare,
    protect,
    repository,
    raw,
    raw_without_identity,
    status,
    submit,
)


@pytest.fixture(autouse=True)
def _isolated_hermes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERMES_HOME", "/tmp/jobquest-no-active-hermes")


def _seed_ambiguous_candidates() -> None:
    repository = JsonOpportunityRepository(
        Path(os.environ["JOBQUEST_DATA_DIR"]) / "opportunities.json"
    )
    for index in range(2):
        opportunity_id = f"ambiguous-candidate-{index}"
        repository.upsert_opportunity(
            {
                "opportunity_id": opportunity_id,
                "job_title": "Engineer",
                "company": "Acme",
                "location": "Remote",
                "description": "Python FastAPI PostgreSQL",
                "canonical_url": f"https://example.com/existing/ambiguous/{index}",
            }
        )
        repository.add_alias(
            opportunity_id,
            "canonical_url",
            f"https://example.com/existing/ambiguous/{index}",
        )


def _l2_only_submission(
    opportunity_id: str, l2: dict[str, Any]
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "l2": l2,
        "preliminary": None,
        "final": None,
        "correction_attempt": 0,
    }


def _retain_submission(
    opportunity_id: str,
    *,
    preliminary: dict[str, Any] | None = None,
    final: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "opportunity_id": opportunity_id,
        "l2": l2_retain(opportunity_id),
        "preliminary": preliminary,
        "final": final,
        "correction_attempt": 0,
    }


def _final_evaluation(
    opportunity_id: str, *, not_suitable: bool
) -> dict[str, Any]:
    if not_suitable:
        return evaluation(
            opportunity_id,
            stage="FINAL",
            overall="Not Suitable",
            recommendation="Not Recommended",
            mandatory_barrier=True,
            barrier_evidence={"basis": "synthetic_barrier"},
            barrier_confidence="High",
        )
    return evaluation(
        opportunity_id,
        stage="FINAL",
        overall="Strong Match",
        recommendation="Recommended",
    )


def test_mixed_scope_has_terminal_or_explicit_unresolved_and_never_false_completes() -> None:
    _seed_ambiguous_candidates()

    terminal_raws = [
        raw("mixed-0001", title="Backend Engineer", company="Globex"),
        raw("mixed-0002", title="Senior Backend Engineer", company="Globex"),
        raw("mixed-0003", title="Platform Engineer", company="Globex"),
        raw("mixed-0004", title="Infrastructure Engineer", company="Globex"),
        raw("mixed-0005", title="Data Scientist", company="Initech"),
        raw("mixed-0006", title="Senior Data Scientist", company="Initech"),
        raw("mixed-0007", title="Machine Learning Engineer", company="Initech"),
        raw("mixed-0008", title="Analytics Engineer", company="Initech"),
        raw("mixed-0009", title="DevOps Engineer", company="Umbrella"),
        raw("mixed-0010", title="Site Reliability Engineer", company="Umbrella"),
        raw("mixed-0011", title="Cloud Engineer", company="Umbrella"),
        raw("mixed-0012", title="QA Engineer", company="Stark"),
        raw("mixed-0013", title="Automation Engineer", company="Stark"),
        raw("mixed-0014", title="Security Engineer", company="Stark"),
    ]
    ambiguous_raws = [
        raw_without_identity(
            "Engineer", "Acme", description="Python FastAPI PostgreSQL"
        ),
    ]
    payload_data = payload(
        "commit5-mixed", terminal_raws + ambiguous_raws
    )
    prepared = prepare(payload_data)
    assert prepared["ok"], prepared.get("error")
    scope_opportunity_ids = prepared["scope"]["opportunity_ids"]
    assert len(scope_opportunity_ids) == 14
    assert prepared["scope"]["unresolved_identity_count"] == 1
    assert prepared["counts"]["declared_unique_count"] == 15
    assert prepared["counts"]["terminal_assessments"] == 0
    assert prepared["counts"]["remaining_assessments"] == 15

    retain_suitable = scope_opportunity_ids[:6]
    retain_not_suitable = scope_opportunity_ids[6:10]
    excluded = scope_opportunity_ids[10:12]
    deferred = scope_opportunity_ids[12:14]

    retain_ids = retain_suitable + retain_not_suitable
    first_submissions = [
        _retain_submission(
            opportunity_id,
            preliminary=evaluation(opportunity_id, stage="PRELIMINARY"),
        )
        for opportunity_id in retain_ids
    ]
    first_submissions += [
        _l2_only_submission(opportunity_id, l2_exclude(opportunity_id))
        for opportunity_id in excluded
    ]
    first_submissions += [
        _l2_only_submission(opportunity_id, l2_defer(opportunity_id))
        for opportunity_id in deferred
    ]
    first = submit(payload_data, first_submissions, common(payload_data, scope_opportunity_ids))
    assert first["ok"], first.get("error")
    assert first["status"] == "Partial"
    assert first["counts"]["terminal_assessments"] == 4
    assert first["counts"]["remaining_work_items"] >= 10

    final_submissions = [
        _retain_submission(
            opportunity_id,
            final=_final_evaluation(
                opportunity_id, not_suitable=opportunity_id in retain_not_suitable
            ),
        )
        for opportunity_id in retain_ids
    ]
    second = submit(
        payload_data,
        final_submissions,
        common(payload_data, scope_opportunity_ids),
    )
    assert second["ok"], second.get("error")
    assert second["status"] == "Partial"
    assert second["counts"]["terminal_assessments"] == 14
    assert second["counts"]["remaining_assessments"] == 1

    current_status = status("commit5-mixed")
    l2_items = [
        item for item in current_status["work_items"] if item["stage"] == "L2"
    ]
    identity_items = [
        item
        for item in current_status["work_items"]
        if item["stage"] == "IDENTITY_RECONCILIATION"
    ]
    assert current_status["status"] == "Partial"
    assert current_status["assessment_status"] == "Partial"
    assert current_status["counts"]["terminal_assessments"] == 14
    assert current_status["counts"]["remaining_assessments"] == 1
    assert current_status["counts"]["declared_unique_count"] == 15
    assert current_status["counts"]["remaining_work_items"] == len(identity_items)
    assert len(identity_items) >= 1
    assert all(
        item["status"] == "UNRESOLVED_IDENTITY" for item in identity_items
    )
    assert current_status["counts"]["remaining_assessments"] == len(
        current_status["counts"]["remaining_assessment_opportunity_ids"]
    )
    assert current_status["counts"]["remaining_assessment_opportunity_ids"] == [
        identity_items[0]["opportunity_id"]
    ]
    assert len({raw_id for item in identity_items for raw_id in item["raw_listing_ids"]}) == 1
    assert current_status["counts"]["terminal_outcomes"] == {
        "SUITABLE": 6,
        "NOT_SUITABLE": 6,
        "INSUFFICIENT_INFORMATION": 2,
    }

    assert len(l2_items) == 14
    assert all(item["status"] == "ASSESSED" for item in l2_items)

    stored = repository()
    for opportunity_id in scope_opportunity_ids:
        result = stored.current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
        assert result is not None
        assert is_terminal_assessment_result(result)

    unresolved_ids = {
        item["opportunity_id"]
        for item in identity_items
    }
    assert unresolved_ids.isdisjoint(set(scope_opportunity_ids))

    finalized = finalize("commit5-mixed")
    assert finalized["ok"] is False
    assert finalized["status"] == "Partial"
    assert "identity reconciliation is unresolved" in finalized["error"]["message"]


def test_unresolved_identity_remains_visible_in_status_counts_and_work_items() -> None:
    _seed_ambiguous_candidates()
    payload_data = payload(
        "commit5-report",
        [
            raw(
                "report-0001",
                title="Report Backend Engineer",
                company="Globex",
            ),
            raw_without_identity(
                "Engineer", "Acme", description="Python FastAPI PostgreSQL"
            ),
        ],
    )
    prepared = prepare(payload_data)
    assert prepared["ok"], prepared.get("error")
    scope_ids = prepared["scope"]["opportunity_ids"]
    assert len(scope_ids) == 1
    assert prepared["counts"]["declared_unique_count"] == 2
    assert prepared["counts"]["remaining_assessments"] == 2
    submission = _retain_submission(
        scope_ids[0],
        preliminary=evaluation(scope_ids[0], stage="PRELIMINARY"),
        final=_final_evaluation(scope_ids[0], not_suitable=False),
    )
    submitted = submit(
        payload_data, [submission], common(payload_data, scope_ids)
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["counts"]["terminal_assessments"] == 1
    assert submitted["counts"]["remaining_assessments"] == 1
    assert submitted["counts"]["remaining_work_items"] == 1
    assert submitted["counts"]["unresolved_identity_work_items"] == 1

    current = status("commit5-report")
    assert current["ok"], current.get("error")
    assert current["counts"]["terminal_assessments"] == 1
    assert current["counts"]["remaining_assessments"] == 1
    identity_items = [
        item
        for item in current["work_items"]
        if item["stage"] == "IDENTITY_RECONCILIATION"
    ]
    assert len(identity_items) == 1
    assert all(
        item["status"] == "UNRESOLVED_IDENTITY" for item in identity_items
    )
    provisional_id = identity_items[0]["opportunity_id"]
    assert provisional_id not in scope_ids
    assert current["counts"]["remaining_assessment_opportunity_ids"] == [
        provisional_id
    ]
    assert current["counts"]["remaining_assessments"] == len(
        current["counts"]["remaining_assessment_opportunity_ids"]
    )
    ambiguous_raw_id = identity_items[0]["raw_listing_ids"][0]
    assert len(identity_items[0]["raw_listing_ids"]) == 1
    assert ambiguous_raw_id in current["scope"]["raw_listing_ids"]

    rejected = finalize("commit5-report")
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "identity reconciliation is unresolved" in rejected["error"]["message"]


def test_historical_30_plus_1108_protects_existing_and_scopes_new_work() -> None:
    historical_raws = [
        raw(
            f"historical-{index:03d}",
            title=f"Historical Engineer {index}",
            company="Historic Corp",
        )
        for index in range(30)
    ]
    historical_payload = payload(
        "commit5-historical-source", historical_raws
    )
    historical_prepared = prepare(historical_payload)
    assert historical_prepared["ok"], historical_prepared.get("error")
    historical_ids = historical_prepared["scope"]["opportunity_ids"]
    assert len(historical_ids) == 30

    historical_submit = submit(
        historical_payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": l2_exclude(
                    opportunity_id,
                    rule_id="HISTORICAL_RULE",
                    codes=("historical_assessment",),
                    evidence={"basis": "historical_source"},
                ),
                "preliminary": None,
                "final": None,
                "correction_attempt": 0,
            }
            for opportunity_id in historical_ids
        ],
    )
    assert historical_submit["ok"], historical_submit.get("error")
    assert historical_submit["status"] == "ReadyToFinalize"
    historical_final = finalize("commit5-historical-source")
    assert historical_final["ok"], historical_final.get("error")
    assert historical_final["status"] == "Completed"

    stored = repository()
    before: dict[str, Any] = {}
    for opportunity_id in historical_ids:
        result = stored.current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
        assert result is not None
        assert is_terminal_assessment_result(result)
        before[opportunity_id] = result

    new_raws = [
        raw(
            f"new-{index:04d}",
            title=f"New Engineer {index}",
            company="New Corp",
        )
        for index in range(1108)
    ]
    scope_payload = payload(
        "commit5-historical-scope", historical_raws + new_raws
    )
    prepared = prepare(scope_payload)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["raw_record_count"] == 1138
    assert prepared["scope"]["unique_opportunity_count"] == 1138
    assert prepared["scope"]["duplicate_raw_listing_count"] == 0
    assert prepared["scope"]["unresolved_identity_count"] == 0
    assert len(prepared["scope"]["raw_listing_ids"]) == 1138
    assert prepared["counts"]["total_work_items"] == 1138
    assert prepared["counts"]["remaining_work_items"] == 1108
    assert prepared["counts"]["terminal_assessments"] == 30
    assert prepared["counts"]["preserved_assessments"] == 0
    assert prepared["counts"]["newly_assessed"] == 30
    assert prepared["counts"]["declared_unique_count"] == 1138

    scope_opportunity_ids = prepared["scope"]["opportunity_ids"]
    historical_set = set(historical_ids)
    protected_ids = [
        opportunity_id
        for opportunity_id in scope_opportunity_ids
        if opportunity_id in historical_set
    ]
    new_ids = [
        opportunity_id
        for opportunity_id in scope_opportunity_ids
        if opportunity_id not in historical_set
    ]
    assert len(protected_ids) == 30
    assert len(new_ids) == 1108

    for opportunity_id in protected_ids:
        result = repository().current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
        assert result is not None
        assert result.assessment_id == before[opportunity_id].assessment_id
        assert result.assessment_outcome == before[opportunity_id].assessment_outcome
        assert result.assessed_at == before[opportunity_id].assessed_at

    protection = protect(
        "commit5-historical-scope",
        [
            {
                "opportunity_id": opportunity_id,
                "assessment_id": before[opportunity_id].assessment_id,
                "reason": "pre-existing historical assessment",
            }
            for opportunity_id in protected_ids
        ],
    )
    assert protection["ok"], protection.get("error")
    assert protection["protected_assessments"] == 30
    assert protection["newly_assessed_opportunities"] == 0

    after_protect = status("commit5-historical-scope")
    assert after_protect["status"] == "Partial"
    assert after_protect["counts"]["preserved_assessments"] == 30
    assert after_protect["counts"]["terminal_assessments"] == 30
    assert after_protect["counts"]["newly_assessed"] == 0
    assert after_protect["counts"]["remaining_work_items"] == 1108
    assert after_protect["counts"]["declared_unique_count"] == 1138

    sample_status = status("commit5-historical-scope")
    assert sample_status["status"] == "Partial"
    assert sample_status["counts"]["terminal_assessments"] == 30
    assert sample_status["counts"]["preserved_assessments"] == 30
    assert sample_status["counts"]["newly_assessed"] == 0
    assert sample_status["counts"]["remaining_work_items"] == 1108
    assert sample_status["counts"]["remaining_assessments"] == 1108
    assert sample_status["counts"]["declared_unique_count"] == 1138

    for opportunity_id in protected_ids:
        result = repository().current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
        assert result is not None
        assert result.assessment_id == before[opportunity_id].assessment_id
        assert result.assessment_outcome == before[opportunity_id].assessment_outcome
        assert result.assessed_at == before[opportunity_id].assessed_at

    items = repository().list_work_items("commit5-historical-scope")
    assert len(items) == 1138
    l2_items = [item for item in items if item.stage == "L2"]
    assert len(l2_items) == 1138
    assessed_ids = {
        item.opportunity_id
        for item in l2_items
        if item.status == "ASSESSED"
    }
    pending_ids = {
        item.opportunity_id
        for item in l2_items
        if item.status != "ASSESSED"
    }
    assert assessed_ids == set(protected_ids)
    assert pending_ids == set(new_ids)
    assert len(pending_ids) == 1108
    assert all(
        item.status == "PENDING" for item in l2_items if item.opportunity_id in pending_ids
    )

    entries = ledger()
    protected_keys = {f"l2:{opportunity_id}:policy" for opportunity_id in protected_ids}
    new_keys = {f"l2:{opportunity_id}:policy" for opportunity_id in new_ids}
    protected_entries = [
        entry
        for entry in entries
        if entry["scope"] == "commit5-historical-scope"
        and entry["stage"] == "L2"
        and entry["logical_call_id"] in protected_keys
    ]
    new_entries = [
        entry
        for entry in entries
        if entry["scope"] == "commit5-historical-scope"
        and entry["stage"] == "L2"
        and entry["logical_call_id"] in new_keys
    ]
    assert protected_entries == []
    assert new_entries == []


def _historical_thirty(run_id: str) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    historical_raws = [
        raw(
            f"historical-{index:03d}",
            title=f"Historical Engineer {index}",
            company="Historic Corp",
        )
        for index in range(30)
    ]
    historical_payload = payload(f"{run_id}-source", historical_raws)
    historical_prepared = prepare(historical_payload)
    assert historical_prepared["ok"], historical_prepared.get("error")
    historical_ids = historical_prepared["scope"]["opportunity_ids"]
    assert len(historical_ids) == 30
    historical_submit = submit(
        historical_payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": l2_exclude(
                    opportunity_id,
                    rule_id="HISTORICAL_RULE",
                    codes=("historical_assessment",),
                    evidence={"basis": "historical_source"},
                ),
                "preliminary": None,
                "final": None,
                "correction_attempt": 0,
            }
            for opportunity_id in historical_ids
        ],
    )
    assert historical_submit["ok"], historical_submit.get("error")
    assert historical_submit["status"] == "ReadyToFinalize"
    historical_final = finalize(f"{run_id}-source")
    assert historical_final["ok"], historical_final.get("error")
    assert historical_final["status"] == "Completed"
    before = {
        opportunity_id: repository().current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
        for opportunity_id in historical_ids
    }
    assert all(result is not None for result in before.values())
    return historical_raws, historical_ids, before  # type: ignore[arg-type]


def test_historical_30_plus_5_protects_and_finalizes_new_batch() -> None:
    historical_raws, historical_ids, before = _historical_thirty(
        "commit5-small"
    )
    new_raws = [
        raw(
            f"new-small-{index}",
            title=f"Small New Engineer {index}",
            company="Small New Corp",
        )
        for index in range(5)
    ]
    scope_payload = payload(
        "commit5-small-scope", historical_raws + new_raws
    )
    prepared = prepare(scope_payload)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["raw_record_count"] == 35
    assert prepared["scope"]["unique_opportunity_count"] == 35
    assert prepared["counts"]["total_work_items"] == 35
    assert prepared["counts"]["remaining_work_items"] == 5
    assert prepared["counts"]["terminal_assessments"] == 30
    assert prepared["counts"]["preserved_assessments"] == 0
    assert prepared["counts"]["newly_assessed"] == 30
    assert prepared["counts"]["declared_unique_count"] == 35

    scope_opportunity_ids = prepared["scope"]["opportunity_ids"]
    historical_set = set(historical_ids)
    protected_ids = [
        opportunity_id
        for opportunity_id in scope_opportunity_ids
        if opportunity_id in historical_set
    ]
    new_ids = [
        opportunity_id
        for opportunity_id in scope_opportunity_ids
        if opportunity_id not in historical_set
    ]
    assert len(protected_ids) == 30
    assert len(new_ids) == 5

    protection = protect(
        "commit5-small-scope",
        [
            {
                "opportunity_id": opportunity_id,
                "assessment_id": before[opportunity_id].assessment_id,
                "reason": "pre-existing historical assessment",
            }
            for opportunity_id in protected_ids
        ],
    )
    assert protection["ok"], protection.get("error")
    assert protection["protected_assessments"] == 30
    assert protection["newly_assessed_opportunities"] == 0

    after_protect = status("commit5-small-scope")
    assert after_protect["status"] == "Partial"
    assert after_protect["counts"]["preserved_assessments"] == 30
    assert after_protect["counts"]["terminal_assessments"] == 30
    assert after_protect["counts"]["newly_assessed"] == 0
    assert after_protect["counts"]["remaining_work_items"] == 5
    assert after_protect["counts"]["declared_unique_count"] == 35

    submitted = submit(
        scope_payload,
        [
            {
                "opportunity_id": opportunity_id,
                "l2": l2_exclude(
                    opportunity_id,
                    rule_id="COMMIT5_SMALL_NEW_RULE",
                    codes=("synthetic_small_new",),
                    evidence={"basis": "synthetic_small_new"},
                ),
                "preliminary": None,
                "final": None,
                "correction_attempt": 0,
            }
            for opportunity_id in new_ids
        ],
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"

    ready = status("commit5-small-scope")
    assert ready["status"] == "ReadyToFinalize"
    assert ready["counts"]["terminal_assessments"] == 35
    assert ready["counts"]["preserved_assessments"] == 30
    assert ready["counts"]["newly_assessed"] == 5
    assert ready["counts"]["remaining_work_items"] == 0
    assert ready["counts"]["remaining_assessments"] == 0
    assert ready["counts"]["declared_unique_count"] == 35

    finalized = finalize("commit5-small-scope")
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["declared_unique_count"] == 35
    assert finalized["counts"]["protected_assessments"] == 30
    assert finalized["counts"]["newly_assessed_opportunities"] == 5
    assert finalized["counts"]["terminal_assessments"] == 35
    assert finalized["ledger"]["preserved_count"] == 30
    assert finalized["ledger"]["newly_assessed_count"] == 5
    assert finalized["ledger"]["terminal_assessed_count"] == 35
    assert set(
        finalized["ledger"]["metrics"]["protected_opportunity_ids"]
    ) == set(protected_ids)
    assert len(
        finalized["ledger"]["metrics"]["newly_assessed_opportunity_ids"]
    ) == 5
    assert set(
        finalized["ledger"]["metrics"]["newly_assessed_opportunity_ids"]
    ).isdisjoint(set(protected_ids))

    for opportunity_id in protected_ids:
        result = repository().current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
        assert result is not None
        assert result.assessment_id == before[opportunity_id].assessment_id
        assert result.assessment_outcome == before[opportunity_id].assessment_outcome
        assert result.assessed_at == before[opportunity_id].assessed_at

    items = repository().list_work_items("commit5-small-scope")
    assert len(items) == 35
    assert all(item.stage == "L2" for item in items)
    assert all(item.status == "ASSESSED" for item in items)

    entries = ledger()
    protected_keys = {f"l2:{opportunity_id}:policy" for opportunity_id in protected_ids}
    new_keys = {f"l2:{opportunity_id}:policy" for opportunity_id in new_ids}
    protected_entries = [
        entry
        for entry in entries
        if entry["scope"] == "commit5-small-scope"
        and entry["stage"] == "L2"
        and entry["logical_call_id"] in protected_keys
    ]
    new_entries = [
        entry
        for entry in entries
        if entry["scope"] == "commit5-small-scope"
        and entry["stage"] == "L2"
        and entry["logical_call_id"] in new_keys
    ]
    assert protected_entries == []
    assert len(new_entries) == 5
    assert len({entry["logical_call_id"] for entry in new_entries}) == 5
    assert all(
        entry["attempt"] == 1 and entry["status"] == "SUCCEEDED"
        for entry in new_entries
    )


@pytest.mark.skipif(
    os.environ.get("COMMIT5_FULL_1108") != "1",
    reason="opt-in: full 1108 public submissions take roughly 10 minutes",
)
def test_historical_30_plus_1108_full_completion_opt_in() -> None:
    historical_raws, historical_ids, before = _historical_thirty(
        "commit5-full"
    )
    new_raws = [
        raw(
            f"new-full-{index:04d}",
            title=f"Full New Engineer {index}",
            company="Full New Corp",
        )
        for index in range(1108)
    ]
    scope_payload = payload(
        "commit5-full-scope", historical_raws + new_raws
    )
    prepared = prepare(scope_payload)
    assert prepared["ok"], prepared.get("error")
    assert prepared["scope"]["raw_record_count"] == 1138
    assert prepared["scope"]["unique_opportunity_count"] == 1138
    assert prepared["counts"]["total_work_items"] == 1138
    assert prepared["counts"]["remaining_work_items"] == 1108
    assert prepared["counts"]["terminal_assessments"] == 30
    assert prepared["counts"]["preserved_assessments"] == 0
    assert prepared["counts"]["newly_assessed"] == 30
    assert prepared["counts"]["declared_unique_count"] == 1138

    scope_opportunity_ids = prepared["scope"]["opportunity_ids"]
    historical_set = set(historical_ids)
    protected_ids = [
        opportunity_id
        for opportunity_id in scope_opportunity_ids
        if opportunity_id in historical_set
    ]
    new_ids = [
        opportunity_id
        for opportunity_id in scope_opportunity_ids
        if opportunity_id not in historical_set
    ]
    assert len(protected_ids) == 30
    assert len(new_ids) == 1108

    protection = protect(
        "commit5-full-scope",
        [
            {
                "opportunity_id": opportunity_id,
                "assessment_id": before[opportunity_id].assessment_id,
                "reason": "pre-existing historical assessment",
            }
            for opportunity_id in protected_ids
        ],
    )
    assert protection["ok"], protection.get("error")
    assert protection["protected_assessments"] == 30
    assert protection["newly_assessed_opportunities"] == 0

    submissions = [
        {
            "opportunity_id": opportunity_id,
            "l2": l2_exclude(
                opportunity_id,
                rule_id="COMMIT5_FULL_NEW_RULE",
                codes=("synthetic_full_new",),
                evidence={"basis": "synthetic_full_new"},
            ),
            "preliminary": None,
            "final": None,
            "correction_attempt": 0,
        }
        for opportunity_id in new_ids
    ]
    for start in range(0, len(submissions), 100):
        batch = submissions[start : start + 100]
        submitted = submit(scope_payload, batch)
        assert submitted["ok"], submitted.get("error")
        assert submitted["status"] != "Completed"

    ready = status("commit5-full-scope")
    assert ready["status"] == "ReadyToFinalize"
    assert ready["counts"]["terminal_assessments"] == 1138
    assert ready["counts"]["preserved_assessments"] == 30
    assert ready["counts"]["newly_assessed"] == 1108
    assert ready["counts"]["remaining_work_items"] == 0
    assert ready["counts"]["remaining_assessments"] == 0
    assert ready["counts"]["declared_unique_count"] == 1138

    finalized = finalize("commit5-full-scope")
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["declared_unique_count"] == 1138
    assert finalized["counts"]["protected_assessments"] == 30
    assert finalized["counts"]["newly_assessed_opportunities"] == 1108
    assert finalized["counts"]["terminal_assessments"] == 1138
    assert finalized["ledger"]["preserved_count"] == 30
    assert finalized["ledger"]["newly_assessed_count"] == 1108
    assert finalized["ledger"]["terminal_assessed_count"] == 1138
    assert set(
        finalized["ledger"]["metrics"]["protected_opportunity_ids"]
    ) == set(protected_ids)
    assert len(
        finalized["ledger"]["metrics"]["newly_assessed_opportunity_ids"]
    ) == 1108
    assert set(
        finalized["ledger"]["metrics"]["newly_assessed_opportunity_ids"]
    ).isdisjoint(set(protected_ids))

    for opportunity_id in protected_ids:
        result = repository().current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
        assert result is not None
        assert result.assessment_id == before[opportunity_id].assessment_id
        assert result.assessment_outcome == before[opportunity_id].assessment_outcome
        assert result.assessed_at == before[opportunity_id].assessed_at

    items = repository().list_work_items("commit5-full-scope")
    assert len(items) == 1138
    assert all(item.stage == "L2" for item in items)
    assert all(item.status == "ASSESSED" for item in items)

    entries = ledger()
    protected_keys = {f"l2:{opportunity_id}:policy" for opportunity_id in protected_ids}
    new_keys = {f"l2:{opportunity_id}:policy" for opportunity_id in new_ids}
    protected_entries = [
        entry
        for entry in entries
        if entry["scope"] == "commit5-full-scope"
        and entry["stage"] == "L2"
        and entry["logical_call_id"] in protected_keys
    ]
    new_entries = [
        entry
        for entry in entries
        if entry["scope"] == "commit5-full-scope"
        and entry["stage"] == "L2"
        and entry["logical_call_id"] in new_keys
    ]
    assert protected_entries == []
    assert len(new_entries) == 1108
    assert len({entry["logical_call_id"] for entry in new_entries}) == 1108
    assert all(
        entry["attempt"] == 1 and entry["status"] == "SUCCEEDED"
        for entry in new_entries
    )