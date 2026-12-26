"""Durable assessment work items and canonical terminal assessment results.

A work item records what JobQuest still owes for an opportunity and stage.  A
work item reaching ``ASSESSED`` is not, by itself, evidence that the opportunity
has a completed job assessment.  The canonical terminal result is persisted
separately in :class:`AssessmentResult` and must independently be terminal
before a run can be finalized.

Keeping the two models separate is deliberate: L2 can complete a non-retain
screening assessment while a RETAIN opportunity still owes a detailed final, and
an L2 work item can be ``ASSESSED`` while no valid terminal result has been
recorded yet.  The repository stores both; validation rejects any attempt to
treat a work item alone as a completed assessment.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

WORK_ITEM_STAGES = (
    "L2",
    "PRELIMINARY",
    "FINAL",
    "IDENTITY_RECONCILIATION",
)
WORK_ITEM_STATUSES = (
    "PENDING",
    "IN_PROGRESS",
    "ASSESSED",
    "RESOLVED",
    "PENDING_RESEARCH",
    "RETRYABLE",
    "FAILED",
    "BLOCKED",
    "UNRESOLVED_IDENTITY",
)

ASSESSMENT_RESULT_STATUSES = (
    "NOT_ASSESSED",
    "PENDING",
    "ASSESSED",
    "FAILED",
    "BLOCKED",
    "UNRESOLVED_IDENTITY",
)
ASSESSMENT_OUTCOMES = (
    "SUITABLE",
    "NOT_SUITABLE",
    "INSUFFICIENT_INFORMATION",
)
TERMINAL_ASSESSMENT_STATUS = "ASSESSED"
TERMINAL_OUTCOMES = frozenset(ASSESSMENT_OUTCOMES)


class AssessmentValidationError(ValueError):
    """Raised when assessment work or a terminal result is malformed."""


@dataclass
class AssessmentWorkItem:
    run_id: str
    opportunity_id: str
    stage: str
    status: str = "PENDING"
    attempt_count: int = 0
    last_error: str = ""
    blocked_reason: str = ""
    updated_at: str = ""
    completed_at: str | None = None
    raw_listing_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.raw_listing_ids = list(dict.fromkeys(self.raw_listing_ids or []))
        if self.stage not in WORK_ITEM_STAGES:
            raise AssessmentValidationError(
                f"invalid assessment work-item stage: {self.stage!r}"
            )
        if self.status not in WORK_ITEM_STATUSES:
            raise AssessmentValidationError(
                f"invalid assessment work-item status: {self.status!r}"
            )
        if self.attempt_count < 0:
            raise AssessmentValidationError("attempt_count cannot be negative")
        if self.status in {"ASSESSED", "RESOLVED"} and not self.completed_at:
            raise AssessmentValidationError(
                f"a {self.status} work item requires completed_at"
            )
        if self.status not in {"ASSESSED", "RESOLVED"}:
            self.completed_at = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "opportunity_id": self.opportunity_id,
            "stage": self.stage,
            "status": self.status,
            "attempt_count": self.attempt_count,
            "last_error": self.last_error,
            "blocked_reason": self.blocked_reason,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
            "raw_listing_ids": list(self.raw_listing_ids),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AssessmentWorkItem":
        return cls(
            run_id=str(data["run_id"]),
            opportunity_id=str(data["opportunity_id"]),
            stage=str(data["stage"]),
            status=str(data.get("status") or "PENDING"),
            attempt_count=int(data.get("attempt_count") or 0),
            last_error=str(data.get("last_error") or ""),
            blocked_reason=str(data.get("blocked_reason") or ""),
            updated_at=str(data.get("updated_at") or ""),
            completed_at=data.get("completed_at"),
            raw_listing_ids=list(data.get("raw_listing_ids") or []),
        )


@dataclass
class AssessmentResult:
    opportunity_id: str
    candidate_id: str
    policy_id: str
    assessment_status: str = "NOT_ASSESSED"
    assessment_outcome: str | None = None
    missing_information: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)
    assessed_at: str = ""
    supersedes_id: int | None = None
    is_current: bool = True
    assessment_id: int | None = None
    created_at: str = ""

    def __post_init__(self) -> None:
        self.missing_information = list(self.missing_information or [])
        self.evidence = dict(self.evidence or {})

        if self.assessment_status not in ASSESSMENT_RESULT_STATUSES:
            raise AssessmentValidationError(
                "invalid assessment result status: "
                f"{self.assessment_status!r}"
            )

        if self.assessment_status == TERMINAL_ASSESSMENT_STATUS:
            if self.assessment_outcome not in TERMINAL_OUTCOMES:
                raise AssessmentValidationError(
                    "an ASSESSED result requires SUITABLE, "
                    "NOT_SUITABLE, or INSUFFICIENT_INFORMATION"
                )
            if not self.evidence:
                raise AssessmentValidationError(
                    "an ASSESSED result requires evidence"
                )
            if not self.assessed_at:
                raise AssessmentValidationError(
                    "an ASSESSED result requires assessed_at"
                )
            if (
                self.assessment_outcome == "INSUFFICIENT_INFORMATION"
                and not self.missing_information
            ):
                raise AssessmentValidationError(
                    "an INSUFFICIENT_INFORMATION result requires "
                    "missing_information"
                )
        elif self.assessment_outcome is not None:
            raise AssessmentValidationError(
                "only an ASSESSED result may carry a terminal assessment_outcome"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "assessment_id": self.assessment_id,
            "opportunity_id": self.opportunity_id,
            "candidate_id": self.candidate_id,
            "policy_id": self.policy_id,
            "assessment_status": self.assessment_status,
            "assessment_outcome": self.assessment_outcome,
            "missing_information": list(self.missing_information),
            "evidence": self.evidence,
            "assessed_at": self.assessed_at,
            "supersedes_id": self.supersedes_id,
            "is_current": self.is_current,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AssessmentResult":
        assessment_id = data.get("assessment_id")
        supersedes_id = data.get("supersedes_id")
        return cls(
            assessment_id=(
                int(assessment_id) if assessment_id is not None else None
            ),
            opportunity_id=str(data["opportunity_id"]),
            candidate_id=str(data["candidate_id"]),
            policy_id=str(data["policy_id"]),
            assessment_status=str(
                data.get("assessment_status") or "NOT_ASSESSED"
            ),
            assessment_outcome=data.get("assessment_outcome"),
            missing_information=list(data.get("missing_information") or []),
            evidence=dict(data.get("evidence") or {}),
            assessed_at=str(data.get("assessed_at") or ""),
            supersedes_id=(
                int(supersedes_id) if supersedes_id is not None else None
            ),
            is_current=bool(data.get("is_current", True)),
            created_at=str(data.get("created_at") or ""),
        )


def is_terminal_assessment_result(
    result: AssessmentResult | None,
) -> bool:
    """Return whether *result* is a persisted, validated terminal result."""

    return (
        result is not None
        and result.assessment_status == TERMINAL_ASSESSMENT_STATUS
        and result.assessment_outcome in TERMINAL_OUTCOMES
    )


def validate_work_item_assessment(
    item: AssessmentWorkItem,
    result: AssessmentResult | None,
) -> None:
    """Require a terminal result when a work item is marked ASSESSED.

    This is the explicit guard against a completed L2 work item silently
    standing in for a completed job assessment.  Callers should pass the current
    canonical result for the opportunity/candidate/policy scope; ``None`` or a
    non-terminal result is an error.
    """

    if item.status == "ASSESSED" and not is_terminal_assessment_result(result):
        raise AssessmentValidationError(
            f"work item {item.run_id}/{item.opportunity_id}/{item.stage} is "
            "ASSESSED but no terminal assessment result is present"
        )


@dataclass
class RunProtection:
    run_id: str
    opportunity_id: str
    assessment_id: int | None = None
    reason: str = ""
    created_at: str = ""

    def __post_init__(self) -> None:
        if not self.run_id:
            raise AssessmentValidationError("run_id is required")
        if not self.opportunity_id:
            raise AssessmentValidationError("opportunity_id is required")
        if not self.reason:
            raise AssessmentValidationError("reason is required")

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "opportunity_id": self.opportunity_id,
            "assessment_id": self.assessment_id,
            "reason": self.reason,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RunProtection":
        assessment_id = data.get("assessment_id")
        return cls(
            run_id=str(data["run_id"]),
            opportunity_id=str(data["opportunity_id"]),
            assessment_id=(
                int(assessment_id) if assessment_id is not None else None
            ),
            reason=str(data["reason"]),
            created_at=str(data.get("created_at") or ""),
        )


@dataclass
class RunCompletionLedger:
    """Authoritative snapshot written only by the designated finalize path."""

    run_id: str
    status: str = "COMPLETE"
    finalized_at: str = ""
    declared_unique_count: int = 0
    preserved_count: int = 0
    newly_assessed_count: int = 0
    terminal_assessed_count: int = 0
    pending_count: int = 0
    failed_count: int = 0
    blocked_count: int = 0
    unresolved_identity_count: int = 0
    duplicate_nonjob_invalid_count: int = 0
    detailed_final_count: int = 0
    assessment_status: str = "COMPLETE"
    dimensions: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    run_summary: str = ""

    def __post_init__(self) -> None:
        if not self.run_id:
            raise AssessmentValidationError("run_id is required")
        if self.status != "COMPLETE":
            raise AssessmentValidationError("completion ledger must be COMPLETE")
        if self.assessment_status != "COMPLETE":
            raise AssessmentValidationError(
                "completion ledger requires assessment_status COMPLETE"
            )
        for name in (
            "declared_unique_count",
            "preserved_count",
            "newly_assessed_count",
            "terminal_assessed_count",
            "pending_count",
            "failed_count",
            "blocked_count",
            "unresolved_identity_count",
            "duplicate_nonjob_invalid_count",
            "detailed_final_count",
        ):
            if int(getattr(self, name)) < 0:
                raise AssessmentValidationError(f"{name} cannot be negative")
        if self.preserved_count + self.newly_assessed_count != (
            self.terminal_assessed_count
        ):
            raise AssessmentValidationError(
                "completion ledger preserved + newly assessed must equal terminal"
            )
        if self.declared_unique_count != self.terminal_assessed_count:
            raise AssessmentValidationError(
                "completion ledger requires terminal coverage of declared scope"
            )
        if any(
            getattr(self, name) != 0
            for name in (
                "pending_count",
                "failed_count",
                "blocked_count",
                "unresolved_identity_count",
                "duplicate_nonjob_invalid_count",
            )
        ):
            raise AssessmentValidationError(
                "completion ledger cannot retain unresolved work or invalid records"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "finalized_at": self.finalized_at,
            "declared_unique_count": self.declared_unique_count,
            "preserved_count": self.preserved_count,
            "newly_assessed_count": self.newly_assessed_count,
            "terminal_assessed_count": self.terminal_assessed_count,
            "pending_count": self.pending_count,
            "failed_count": self.failed_count,
            "blocked_count": self.blocked_count,
            "unresolved_identity_count": self.unresolved_identity_count,
            "duplicate_nonjob_invalid_count": (
                self.duplicate_nonjob_invalid_count
            ),
            "detailed_final_count": self.detailed_final_count,
            "assessment_status": self.assessment_status,
            "dimensions": self.dimensions,
            "metrics": self.metrics,
            "run_summary": self.run_summary,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RunCompletionLedger":
        return cls(
            run_id=str(data["run_id"]),
            status=str(data.get("status") or "COMPLETE"),
            finalized_at=str(data.get("finalized_at") or ""),
            declared_unique_count=int(
                data.get("declared_unique_count") or 0
            ),
            preserved_count=int(data.get("preserved_count") or 0),
            newly_assessed_count=int(
                data.get("newly_assessed_count") or 0
            ),
            terminal_assessed_count=int(
                data.get("terminal_assessed_count") or 0
            ),
            pending_count=int(data.get("pending_count") or 0),
            failed_count=int(data.get("failed_count") or 0),
            blocked_count=int(data.get("blocked_count") or 0),
            unresolved_identity_count=int(
                data.get("unresolved_identity_count") or 0
            ),
            duplicate_nonjob_invalid_count=int(
                data.get("duplicate_nonjob_invalid_count") or 0
            ),
            detailed_final_count=int(data.get("detailed_final_count") or 0),
            assessment_status=str(
                data.get("assessment_status") or "COMPLETE"
            ),
            dimensions=dict(data.get("dimensions") or {}),
            metrics=dict(data.get("metrics") or {}),
            run_summary=str(data.get("run_summary") or ""),
        )


@dataclass
class RunReconciliation:
    run_id: str
    declared_unique_count: int
    preserved_count: int = 0
    newly_assessed_count: int = 0
    terminal_assessed_count: int = 0
    pending_count: int = 0
    failed_count: int = 0
    blocked_count: int = 0
    unresolved_identity_count: int = 0
    duplicate_nonjob_invalid_count: int = 0
    detailed_final_count: int = 0
    status: str = "PENDING"
    metrics: dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""

    def __post_init__(self) -> None:
        if not self.run_id:
            raise AssessmentValidationError("run_id is required")
        if self.status not in {
            "PENDING",
            "IN_PROGRESS",
            "COMPLETE",
            "INCOMPLETE",
            "FAILED",
        }:
            raise AssessmentValidationError(
                f"invalid reconciliation status: {self.status!r}"
            )
        for name in (
            "declared_unique_count",
            "preserved_count",
            "newly_assessed_count",
            "terminal_assessed_count",
            "pending_count",
            "failed_count",
            "blocked_count",
            "unresolved_identity_count",
            "duplicate_nonjob_invalid_count",
            "detailed_final_count",
        ):
            if int(getattr(self, name)) < 0:
                raise AssessmentValidationError(f"{name} cannot be negative")

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "declared_unique_count": self.declared_unique_count,
            "preserved_count": self.preserved_count,
            "newly_assessed_count": self.newly_assessed_count,
            "terminal_assessed_count": self.terminal_assessed_count,
            "pending_count": self.pending_count,
            "failed_count": self.failed_count,
            "blocked_count": self.blocked_count,
            "unresolved_identity_count": self.unresolved_identity_count,
            "duplicate_nonjob_invalid_count": (
                self.duplicate_nonjob_invalid_count
            ),
            "detailed_final_count": self.detailed_final_count,
            "status": self.status,
            "metrics": self.metrics,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RunReconciliation":
        return cls(
            run_id=str(data["run_id"]),
            declared_unique_count=int(data["declared_unique_count"]),
            preserved_count=int(data.get("preserved_count") or 0),
            newly_assessed_count=int(
                data.get("newly_assessed_count") or 0
            ),
            terminal_assessed_count=int(
                data.get("terminal_assessed_count") or 0
            ),
            pending_count=int(data.get("pending_count") or 0),
            failed_count=int(data.get("failed_count") or 0),
            blocked_count=int(data.get("blocked_count") or 0),
            unresolved_identity_count=int(
                data.get("unresolved_identity_count") or 0
            ),
            duplicate_nonjob_invalid_count=int(
                data.get("duplicate_nonjob_invalid_count") or 0
            ),
            detailed_final_count=int(
                data.get("detailed_final_count") or 0
            ),
            status=str(data.get("status") or "PENDING"),
            metrics=dict(data.get("metrics") or {}),
            updated_at=str(data.get("updated_at") or ""),
        )


@dataclass
class AssessmentScopeRevision:
    """Append-only scope revision snapshot; the head is stored separately."""

    run_id: str
    revision: int
    revision_kind: str
    scope_id: str
    raw_batch_fingerprint: str
    context_fingerprint: str
    candidate_id: str
    policy_id: str
    raw_listing_ids: list[str] = field(default_factory=list)
    opportunity_ids: list[str] = field(default_factory=list)
    raw_listing_provenance: list[dict[str, Any]] = field(default_factory=list)
    raw_record_fingerprints: dict[str, str] = field(default_factory=dict)
    l1_rows: list[dict[str, Any]] = field(default_factory=list)
    scope_snapshot: dict[str, Any] = field(default_factory=dict)
    parent_scope_id: str = ""
    reason: str = ""
    created_at: str = ""

    def __post_init__(self) -> None:
        self.raw_listing_ids = list(self.raw_listing_ids or [])
        self.opportunity_ids = list(self.opportunity_ids or [])
        self.raw_listing_provenance = [dict(item) for item in self.raw_listing_provenance or []]
        self.raw_record_fingerprints = dict(self.raw_record_fingerprints or {})
        self.l1_rows = [dict(item) for item in self.l1_rows or []]
        self.scope_snapshot = dict(self.scope_snapshot or {})
        if not self.run_id or self.revision < 0:
            raise AssessmentValidationError("scope revision needs run_id and nonnegative revision")
        if self.revision_kind not in {"ORIGINAL", "CONTINUATION"}:
            raise AssessmentValidationError("invalid scope revision kind")
        if not self.scope_id or not self.raw_batch_fingerprint or not self.context_fingerprint:
            raise AssessmentValidationError("scope revision fingerprints and scope_id are required")
        if not self.candidate_id or not self.policy_id:
            raise AssessmentValidationError("scope revision candidate_id and policy_id are required")
        if len(self.raw_listing_ids) != len(set(self.raw_listing_ids)):
            raise AssessmentValidationError("scope revision raw_listing_ids must be unique")
        if len(self.opportunity_ids) != len(set(self.opportunity_ids)):
            raise AssessmentValidationError("scope revision opportunity_ids must be unique")
        if self.revision == 0 and self.parent_scope_id:
            raise AssessmentValidationError("original scope revision cannot have a parent")
        if self.revision > 0 and not self.parent_scope_id:
            raise AssessmentValidationError("continuation scope revision requires a parent")
        if self.revision_kind == "ORIGINAL" and self.revision != 0:
            raise AssessmentValidationError("only revision zero may be ORIGINAL")
        if self.revision_kind == "CONTINUATION" and self.revision == 0:
            raise AssessmentValidationError("revision zero must be ORIGINAL")
        if self.revision_kind == "CONTINUATION" and not self.reason.strip():
            raise AssessmentValidationError("continuation scope revision requires a reason")

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "revision": self.revision,
            "revision_kind": self.revision_kind,
            "scope_id": self.scope_id,
            "parent_scope_id": self.parent_scope_id,
            "raw_batch_fingerprint": self.raw_batch_fingerprint,
            "context_fingerprint": self.context_fingerprint,
            "candidate_id": self.candidate_id,
            "policy_id": self.policy_id,
            "raw_listing_ids": list(self.raw_listing_ids),
            "opportunity_ids": list(self.opportunity_ids),
            "raw_listing_provenance": [dict(item) for item in self.raw_listing_provenance],
            "raw_record_fingerprints": dict(self.raw_record_fingerprints),
            "l1_rows": [dict(item) for item in self.l1_rows],
            "scope_snapshot": dict(self.scope_snapshot),
            "reason": self.reason,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AssessmentScopeRevision":
        return cls(
            run_id=str(data["run_id"]),
            revision=int(data["revision"]),
            revision_kind=str(data["revision_kind"]),
            scope_id=str(data["scope_id"]),
            raw_batch_fingerprint=str(data["raw_batch_fingerprint"]),
            context_fingerprint=str(data["context_fingerprint"]),
            candidate_id=str(data["candidate_id"]),
            policy_id=str(data["policy_id"]),
            raw_listing_ids=list(data.get("raw_listing_ids") or []),
            opportunity_ids=list(data.get("opportunity_ids") or []),
            raw_listing_provenance=list(data.get("raw_listing_provenance") or []),
            raw_record_fingerprints=dict(data.get("raw_record_fingerprints") or {}),
            l1_rows=list(data.get("l1_rows") or []),
            scope_snapshot=dict(data.get("scope_snapshot") or {}),
            parent_scope_id=str(data.get("parent_scope_id") or ""),
            reason=str(data.get("reason") or ""),
            created_at=str(data.get("created_at") or ""),
        )
