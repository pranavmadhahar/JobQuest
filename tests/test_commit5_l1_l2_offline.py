"""Commit 5: L1 validation cannot bypass L2, and valid L2 outcomes map correctly."""

from __future__ import annotations

import pytest

from tests.commit5_support import (
    finalize,
    l2_defer,
    l2_exclude,
    payload,
    prepare,
    raw,
    repository,
    status,
    submit,
)


def _l1_rule() -> dict:
    return {
        "rule_id": "LEGACY_HARD_REVIEW",
        "field": "job_title",
        "operator": "equals",
        "value": "Engineer",
        "reason_code": "legacy_hard_rule",
        "reason_summary": "Legacy review-only exclusion, not a terminal decision",
    }


def _submission(opportunity_id: str, l2: dict) -> dict:
    return {
        "opportunity_id": opportunity_id,
        "l2": l2,
        "preliminary": None,
        "final": None,
        "correction_attempt": 0,
    }


def test_l1_hard_exclusion_requires_l2_and_valid_l2_outcomes_map() -> None:
    run_id = "commit5-l1-l2"
    payload_data = payload(
        run_id,
        [
            raw("l1-engineer", title="Engineer", company="L1 Co"),
            raw("l1-defer", title="Designer", company="Defer Co"),
            raw("l1-exclude", title="Analyst", company="Exclude Co"),
        ],
        l1_rules=[_l1_rule()],
    )

    prepared = prepare(payload_data)
    assert prepared["ok"], prepared.get("error")
    counts = prepared["counts"]
    assert counts["total_work_items"] == 3
    assert counts["remaining_work_items"] == 3
    assert counts["terminal_assessments"] == 0
    assert all(
        item["stage"] == "L2" and item["status"] == "PENDING"
        for item in prepared["work_items"]
    )

    rejected = finalize(run_id)
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "pending" in rejected["error"]["message"].lower()

    opportunity_ids = prepared["scope"]["opportunity_ids"]
    submitted = submit(
        payload_data,
        [
            _submission(
                opportunity_ids[0],
                l2_exclude(
                    opportunity_ids[0],
                    rule_id="L2_EXCLUDE_RULE",
                    codes=("documented_requirement",),
                    evidence={"basis": "synthetic_l2_exclude"},
                ),
            ),
            _submission(
                opportunity_ids[1],
                l2_defer(
                    opportunity_ids[1],
                    missing=("company name",),
                    evidence={"basis": "synthetic_l2_defer"},
                ),
            ),
            _submission(
                opportunity_ids[2],
                l2_exclude(
                    opportunity_ids[2],
                    rule_id="L2_EXCLUDE_RULE",
                    codes=("documented_requirement",),
                    evidence={"basis": "synthetic_l2_exclude"},
                ),
            ),
        ],
    )
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"
    assert submitted["counts"]["terminal_assessments"] == 3
    assert submitted["counts"]["remaining_work_items"] == 0

    outcomes = {}
    for opportunity_id in opportunity_ids:
        result = repository().current_assessment_result(
            opportunity_id, "candidate", "policy"
        )
        assert result is not None
        outcomes[opportunity_id] = result.assessment_outcome
    assert outcomes[opportunity_ids[0]] == "NOT_SUITABLE"
    assert outcomes[opportunity_ids[1]] == "INSUFFICIENT_INFORMATION"
    assert outcomes[opportunity_ids[2]] == "NOT_SUITABLE"

    finalized = finalize(run_id)
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_assessments"] == 3
    assert finalized["counts"]["terminal_outcomes"] == {
        "SUITABLE": 0,
        "NOT_SUITABLE": 2,
        "INSUFFICIENT_INFORMATION": 1,
    }
    assert status(run_id)["status"] == "Completed"