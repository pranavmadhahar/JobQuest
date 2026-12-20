"""Commit 5: only the finalization path completes, and status dimensions stay independent."""

from __future__ import annotations

from scripts.jobquest_sheets import build_run_row
from tests.commit5_support import (
    finalize,
    l2_exclude,
    payload,
    prepare,
    raw,
    status,
    submit,
)


def _submission(opportunity_id: str) -> dict:
    return {
        "opportunity_id": opportunity_id,
        "l2": l2_exclude(
            opportunity_id,
            rule_id="COMMIT5_AUTHORITY_RULE",
            codes=("synthetic_authority",),
            evidence={"basis": "synthetic_authority"},
        ),
        "preliminary": None,
        "final": None,
        "correction_attempt": 0,
    }


def test_only_finalize_completes_and_status_dimensions_remain_independent() -> None:
    run_id = "commit5-authority-dimensions"
    payload_data = payload(
        run_id,
        [
            raw("authority-one", title="Authority One", company="Authority Co"),
            raw("authority-two", title="Authority Two", company="Authority Co"),
        ],
    )
    prepared = prepare(payload_data)
    assert prepared["ok"], prepared.get("error")
    opportunity_ids = prepared["scope"]["opportunity_ids"]
    assert len(opportunity_ids) == 2

    submitted = submit(payload_data, [_submission(opportunity_id) for opportunity_id in opportunity_ids])
    assert submitted["ok"], submitted.get("error")
    assert submitted["status"] == "ReadyToFinalize"
    assert submitted["counts"]["terminal_assessments"] == 2

    current = status(run_id)
    assert current["status"] == "ReadyToFinalize"
    assert current["status"] != "Completed"

    reporting_row = build_run_row(
        {
            "run_id": run_id,
            "assessment_scope": True,
            "run_status": "Completed",
            "run_summary": "reporting attempted to promote an assessment run",
        }
    )
    assert len(reporting_row) == 20
    assert reporting_row[2] == "Partial"

    finalized = finalize(run_id)
    assert finalized["ok"], finalized.get("error")
    assert finalized["status"] == "Completed"
    assert finalized["counts"]["terminal_assessments"] == 2
    assert finalized["counts"]["newly_assessed_opportunities"] == 2

    dimensions = finalized["dimensions"]
    assert dimensions["assessment"] == "COMPLETE"
    assert dimensions["research"] == "NOT_RECORDED"
    assert dimensions["url_verification"] == "NOT_RECORDED"
    assert dimensions["enrichment"] == "NOT_RECORDED"
    assert dimensions["reporting"] == "NOT_RECORDED"
    assert dimensions["synchronization"] == "NOT_RECORDED"