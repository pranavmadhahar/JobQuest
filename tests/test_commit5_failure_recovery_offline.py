"""Commit 5: failed work blocks completion and recovers on resubmission."""

from __future__ import annotations

import pytest

from tests.commit5_support import (
    finalize,
    l2_exclude,
    payload,
    prepare,
    raw,
    repository,
    submit,
)


def _submission(opportunity_id: str) -> dict:
    return {
        "opportunity_id": opportunity_id,
        "l2": l2_exclude(
            opportunity_id,
            rule_id="COMMIT5_RECOVERY_RULE",
            codes=("synthetic_recovery",),
            evidence={"basis": "synthetic_recovery"},
        ),
        "preliminary": None,
        "final": None,
        "correction_attempt": 0,
    }


def test_failed_work_item_blocks_completion_and_recovers_on_resubmission() -> None:
    run_id = "commit5-failure-recovery"
    payload_data = payload(
        run_id,
        [
            raw("recovery-one", title="Recovery One", company="Recovery Co"),
            raw("recovery-two", title="Recovery Two", company="Recovery Co"),
        ],
    )
    prepared = prepare(payload_data)
    assert prepared["ok"], prepared.get("error")
    opportunity_ids = prepared["scope"]["opportunity_ids"]
    assert len(opportunity_ids) == 2

    first = submit(payload_data, [_submission(opportunity_ids[0])])
    assert first["ok"], first.get("error")
    assert first["counts"]["terminal_assessments"] == 1

    repo = repository()
    failed_item = next(
        item
        for item in repo.list_work_items(run_id)
        if item.opportunity_id == opportunity_ids[1]
    )
    failed_item.status = "FAILED"
    failed_item.last_error = "simulated model failure"
    repo.record_work_item(failed_item)

    reconciliation = repo.get_reconciliation(run_id)
    assert reconciliation is not None
    reconciliation.failed_count = 1
    reconciliation.pending_count = 1
    reconciliation.terminal_assessed_count = 1
    reconciliation.newly_assessed_count = 1
    repo.record_reconciliation(reconciliation)

    rejected = finalize(run_id)
    assert rejected["ok"] is False
    assert rejected["status"] == "Partial"
    assert "failed work items" in rejected["error"]["message"]

    recovered = submit(payload_data, [_submission(opportunity_ids[1])])
    assert recovered["ok"], recovered.get("error")
    assert recovered["status"] == "ReadyToFinalize"
    assert recovered["counts"]["terminal_assessments"] == 2
    assert recovered["counts"]["failed_work_items"] == 0
    assert recovered["counts"]["pending_work_items"] == 0
    assert recovered["counts"]["remaining_work_items"] == 0

    finalized = finalize(run_id)
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_assessments"] == 2
    assert finalized["counts"]["newly_assessed_opportunities"] == 2
    assert finalized["ledger"]["preserved_count"] == 0
    assert finalized["ledger"]["newly_assessed_count"] == 2