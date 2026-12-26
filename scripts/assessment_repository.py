"""Normalized assessment persistence for JobQuest.

The pipeline writes L1/L2 decisions and preliminary/final evaluations through
this repository so the assessment rows are independently queryable and
transactionally consistent with the run checkpoint.  The in-memory and JSON
implementations are used by offline tests and explicit offline operation; the
PostgreSQL implementation shares the pipeline connection and is committed by
the existing checkpoint transaction.

Dimension records are the two independent assessment axes (technical alignment
and experience eligibility).  They never infer overall suitability from one
axis: the overall value is derived by the approved matrix and is recorded as
context, not as a third dimension.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from .evaluation import EvaluationRecord
from .screening import L1Result, L2Result, ScreeningDecision
from .assessment_work_items import (
    AssessmentResult,
    AssessmentWorkItem,
    RunCompletionLedger,
    RunProtection,
    RunReconciliation,
    AssessmentScopeRevision,
)


class AssessmentRepositoryError(RuntimeError):
    """Raised when assessment persistence cannot satisfy its invariants."""


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _append_scope_revision(
    revisions: dict[tuple[str, int], AssessmentScopeRevision],
    revision: AssessmentScopeRevision,
) -> AssessmentScopeRevision:
    key = (revision.run_id, revision.revision)
    existing = revisions.get(key)
    if existing is not None:
        if existing.to_dict() == revision.to_dict():
            return existing
        raise AssessmentRepositoryError("scope revision is immutable")
    previous = [
        item for (run_id, _), item in revisions.items() if run_id == revision.run_id
    ]
    expected = max((item.revision for item in previous), default=-1) + 1
    if revision.revision != expected:
        raise AssessmentRepositoryError("scope revision sequence is not contiguous")
    if previous and revision.parent_scope_id != max(previous, key=lambda item: item.revision).scope_id:
        raise AssessmentRepositoryError("scope revision parent does not match history head")
    revisions[key] = revision
    return revision


def _set_scope_revision_head(
    revisions: Mapping[tuple[str, int], AssessmentScopeRevision],
    heads: dict[str, int],
    run_id: str,
    revision: int,
    *,
    expected_revision: int | None,
) -> AssessmentScopeRevision:
    current = heads.get(run_id)
    if current == revision:
        return revisions[(run_id, revision)]
    if current != expected_revision:
        raise AssessmentRepositoryError("active scope revision changed")
    target = revisions.get((run_id, revision))
    if target is None:
        raise AssessmentRepositoryError("scope revision does not exist")
    expected_next = 0 if current is None else current + 1
    if revision != expected_next:
        raise AssessmentRepositoryError("scope revision head cannot skip history")
    heads[run_id] = revision
    return target


_LEDGER_AUTHORITATIVE_KEYS = (
    "run_id",
    "status",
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
    "assessment_status",
    "dimensions",
    "run_summary",
)


def _ledger_metrics_repair_allowed(
    current: RunCompletionLedger, ledger: RunCompletionLedger
) -> bool:
    """Allow refreshing only the embedded metrics snapshot.

    Completion evidence (counts, status, dimensions, run summary) must match
    exactly. The metrics snapshot is bookkeeping captured at submission time;
    finalize refreshes it so it cannot retain a pre-final ReadyToFinalize /
    IN_PROGRESS value while authoritative completion state is already stored.
    """

    current_data = current.to_dict()
    ledger_data = ledger.to_dict()
    return all(
        current_data.get(key) == ledger_data.get(key)
        for key in _LEDGER_AUTHORITATIVE_KEYS
    )


def _ledger_repair_allowed(
    current: RunCompletionLedger, ledger: RunCompletionLedger
) -> bool:
    """Allow the designated finalize path to correct a stale COMPLETE ledger.

    The finalizer validates the full scope, work-item set, terminal canonicals,
    and current decisions before constructing the replacement ledger. This
    guard adds a final low-level check that the replacement is complete,
    covers the same declared scope, and carries metrics consistent with its
    own counts and an empty remaining work-item set. It permits the authoritative
    counts and metrics snapshot to be refreshed, while still preserving the
    original finalization timestamp and refusing incomplete or conflicting
    ledgers.
    """

    if current.status != "COMPLETE" or ledger.status != "COMPLETE":
        return False
    if current.run_id != ledger.run_id:
        return False
    if current.declared_unique_count != ledger.declared_unique_count:
        return False
    if current.terminal_assessed_count != ledger.terminal_assessed_count:
        return False
    if current.detailed_final_count != ledger.detailed_final_count:
        return False
    if current.assessment_status != ledger.assessment_status:
        return False
    if current.dimensions != ledger.dimensions:
        return False
    if (
        ledger.preserved_count + ledger.newly_assessed_count
        != ledger.terminal_assessed_count
    ):
        return False
    if ledger.declared_unique_count != ledger.terminal_assessed_count:
        return False
    work_counts = ledger.metrics.get("work_item_counts")
    if not isinstance(work_counts, dict):
        return False
    if work_counts.get("total_work_items") != work_counts.get(
        "assessed_work_items"
    ):
        return False
    for key in (
        "pending_work_items",
        "retryable_work_items",
        "failed_work_items",
        "blocked_work_items",
        "remaining_work_items",
        "unresolved_identity_work_items",
    ):
        if work_counts.get(key) != 0:
            return False
    if ledger.metrics.get("preserved_assessment_count") != ledger.preserved_count:
        return False
    if ledger.metrics.get("newly_assessed_count") != ledger.newly_assessed_count:
        return False
    if (
        ledger.metrics.get("terminal_assessment_count")
        != ledger.terminal_assessed_count
    ):
        return False
    if ledger.metrics.get("remaining_assessment_count") != 0:
        return False
    if ledger.metrics.get("status") != "COMPLETE":
        return False
    if ledger.metrics.get("pipeline_status") != "Completed":
        return False
    if len(ledger.metrics.get("preserved_assessment_ids") or []) != (
        ledger.preserved_count
    ):
        return False
    if len(ledger.metrics.get("newly_reconciled_assessment_ids") or []) != (
        ledger.newly_assessed_count
    ):
        return False
    return True


def default_dimensions(record: EvaluationRecord) -> list[dict[str, Any]]:
    """Return the two axis dimension records for a normalized evaluation."""

    note = (
        "Axis assessment only. Overall suitability is derived from the approved "
        "technical/experience matrix and is not inferred from this dimension."
    )
    return [
        {
            "dimension_name": "technical_alignment",
            "category": record.technical_alignment,
            "rationale": "",
            "evidence": {
                "axis": "technical_alignment",
                "overall_suitability": record.overall_suitability,
                "note": note,
            },
            "confidence": record.confidence,
        },
        {
            "dimension_name": "experience_eligibility",
            "category": record.experience_eligibility,
            "rationale": "",
            "evidence": {
                "axis": "experience_eligibility",
                "overall_suitability": record.overall_suitability,
                "note": note,
            },
            "confidence": record.confidence,
        },
    ]


class AssessmentRepository(Protocol):
    def record_l1(self, result: L1Result) -> L1Result: ...
    def record_l2(self, result: L2Result) -> L2Result: ...
    def record_decision(self, decision: ScreeningDecision) -> ScreeningDecision: ...
    def record_evaluation(
        self,
        record: EvaluationRecord,
        dimensions: Sequence[Mapping[str, Any]] | None = None,
    ) -> EvaluationRecord: ...
    def current_l1(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> L1Result | None: ...
    def current_l2(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> L2Result | None: ...
    def current_decision(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> ScreeningDecision | None: ...
    def current_evaluation(
        self,
        stage: str,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> EvaluationRecord | None: ...
    def record_work_item(
        self, item: AssessmentWorkItem
    ) -> AssessmentWorkItem: ...
    def get_work_item(
        self, run_id: str, opportunity_id: str, stage: str
    ) -> AssessmentWorkItem | None: ...
    def list_work_items(self, run_id: str) -> list[AssessmentWorkItem]: ...
    def record_assessment_result(
        self, result: AssessmentResult
    ) -> AssessmentResult: ...
    def current_assessment_result(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> AssessmentResult | None: ...
    def list_assessment_results(
        self, opportunity_id: str
    ) -> list[AssessmentResult]: ...
    def protect_assessment(
        self, protection: RunProtection
    ) -> RunProtection: ...
    def list_protections(self, run_id: str) -> list[RunProtection]: ...
    def record_reconciliation(
        self, reconciliation: RunReconciliation
    ) -> RunReconciliation: ...
    def get_reconciliation(self, run_id: str) -> RunReconciliation | None: ...
    def append_scope_revision(
        self, revision: AssessmentScopeRevision
    ) -> AssessmentScopeRevision: ...
    def get_scope_revision(
        self, run_id: str, revision: int
    ) -> AssessmentScopeRevision | None: ...
    def list_scope_revisions(
        self, run_id: str
    ) -> list[AssessmentScopeRevision]: ...
    def get_active_scope_revision(
        self, run_id: str
    ) -> AssessmentScopeRevision | None: ...
    def set_active_scope_revision(
        self, run_id: str, revision: int, *, expected_revision: int | None
    ) -> AssessmentScopeRevision: ...
    def record_completion_ledger(
        self, ledger: RunCompletionLedger, *, repair: bool = False
    ) -> RunCompletionLedger: ...
    def get_completion_ledger(
        self, run_id: str
    ) -> RunCompletionLedger | None: ...
    def save(self) -> None: ...


class InMemoryAssessmentRepository:
    """In-memory normalized assessment store for offline tests."""

    def __init__(self) -> None:
        self.l1_results: list[L1Result] = []
        self.l2_results: list[L2Result] = []
        self.decisions: list[ScreeningDecision] = []
        self.evaluations: list[EvaluationRecord] = []
        self.work_items: dict[tuple[str, str, str], AssessmentWorkItem] = {}
        self.assessment_results: list[AssessmentResult] = []
        self.protections: dict[tuple[str, str], RunProtection] = {}
        self.reconciliations: dict[str, RunReconciliation] = {}
        self.completion_ledgers: dict[str, RunCompletionLedger] = {}
        self.scope_revisions: dict[tuple[str, int], AssessmentScopeRevision] = {}
        self.scope_revision_heads: dict[str, int] = {}
        self._next_id = 1

    def _assign(self, item: Any) -> Any:
        item.id = self._next_id
        self._next_id += 1
        return item

    def _assign_assessment_result(
        self, result: AssessmentResult
    ) -> AssessmentResult:
        if result.assessment_id is None:
            result.assessment_id = self._next_id
            self._next_id += 1
        return result

    def _replace_current(
        self,
        collection: list[Any],
        item: Any,
        scope: tuple[str, str, str],
    ) -> None:
        opportunity_id, candidate_id, policy_id = scope
        for existing in collection:
            if (
                existing.opportunity_id == opportunity_id
                and existing.candidate_id == candidate_id
                and existing.policy_id == policy_id
                and existing.is_current
            ):
                existing.is_current = False
                existing.superseded_by = item.id
        collection.append(item)

    def record_l1(self, result: L1Result) -> L1Result:
        self._assign(result)
        self._replace_current(
            self.l1_results,
            result,
            (result.opportunity_id, result.candidate_id, result.policy_id),
        )
        return result

    def record_l2(self, result: L2Result) -> L2Result:
        self._assign(result)
        self._replace_current(
            self.l2_results,
            result,
            (result.opportunity_id, result.candidate_id, result.policy_id),
        )
        return result

    def record_decision(self, decision: ScreeningDecision) -> ScreeningDecision:
        self._assign(decision)
        self._replace_current(
            self.decisions,
            decision,
            (decision.opportunity_id, decision.candidate_id, decision.policy_id),
        )
        return decision

    def record_evaluation(
        self,
        record: EvaluationRecord,
        dimensions: Sequence[Mapping[str, Any]] | None = None,
    ) -> EvaluationRecord:
        self._assign(record)
        scope = (record.opportunity_id, record.candidate_id, record.policy_id)
        if record.supersedes_id is not None:
            for existing in self.evaluations:
                if existing.id == record.supersedes_id:
                    existing.is_current = False
                    existing.superseded_by = record.id
        for existing in self.evaluations:
            if (
                existing.opportunity_id == record.opportunity_id
                and existing.candidate_id == record.candidate_id
                and existing.policy_id == record.policy_id
                and existing.stage == record.stage
                and existing.is_current
            ):
                existing.is_current = False
                existing.superseded_by = record.id
        self.evaluations.append(record)
        return record

    def current_l1(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> L1Result | None:
        for item in reversed(self.l1_results):
            if (
                item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
                and item.is_current
            ):
                return item
        return None

    def current_l2(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> L2Result | None:
        for item in reversed(self.l2_results):
            if (
                item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
                and item.is_current
            ):
                return item
        return None

    def current_decision(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> ScreeningDecision | None:
        for item in reversed(self.decisions):
            if (
                item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
                and item.is_current
            ):
                return item
        return None

    def current_evaluation(
        self,
        stage: str,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> EvaluationRecord | None:
        for item in reversed(self.evaluations):
            if (
                item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
                and item.stage == stage
                and item.is_current
            ):
                return item
        return None

    def record_work_item(
        self, item: AssessmentWorkItem
    ) -> AssessmentWorkItem:
        self.work_items[(item.run_id, item.opportunity_id, item.stage)] = item
        return item

    def get_work_item(
        self, run_id: str, opportunity_id: str, stage: str
    ) -> AssessmentWorkItem | None:
        return self.work_items.get((run_id, opportunity_id, stage))

    def list_work_items(self, run_id: str) -> list[AssessmentWorkItem]:
        return sorted(
            (
                item
                for item in self.work_items.values()
                if item.run_id == run_id
            ),
            key=lambda item: (item.opportunity_id, item.stage),
        )

    def record_assessment_result(
        self, result: AssessmentResult
    ) -> AssessmentResult:
        self._assign_assessment_result(result)
        if result.is_current:
            current = self.current_assessment_result(
                result.opportunity_id,
                result.candidate_id,
                result.policy_id,
            )
            if (
                current is not None
                and current.assessment_id != result.assessment_id
            ):
                current.is_current = False
                result.supersedes_id = current.assessment_id
        self.assessment_results.append(result)
        return result

    def current_assessment_result(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> AssessmentResult | None:
        for result in reversed(self.assessment_results):
            if (
                result.opportunity_id == opportunity_id
                and result.candidate_id == candidate_id
                and result.policy_id == policy_id
                and result.is_current
            ):
                return result
        return None

    def list_assessment_results(
        self, opportunity_id: str
    ) -> list[AssessmentResult]:
        return sorted(
            (
                result
                for result in self.assessment_results
                if result.opportunity_id == opportunity_id
            ),
            key=lambda result: (
                result.assessment_id or 0,
                result.created_at,
            ),
        )

    def protect_assessment(
        self, protection: RunProtection
    ) -> RunProtection:
        self.protections[
            (protection.run_id, protection.opportunity_id)
        ] = protection
        return protection

    def list_protections(self, run_id: str) -> list[RunProtection]:
        return sorted(
            (
                protection
                for protection in self.protections.values()
                if protection.run_id == run_id
            ),
            key=lambda protection: protection.opportunity_id,
        )

    def record_reconciliation(
        self, reconciliation: RunReconciliation
    ) -> RunReconciliation:
        self.reconciliations[reconciliation.run_id] = reconciliation
        return reconciliation

    def get_reconciliation(
        self, run_id: str
    ) -> RunReconciliation | None:
        return self.reconciliations.get(run_id)

    def append_scope_revision(
        self, revision: AssessmentScopeRevision
    ) -> AssessmentScopeRevision:
        result = _append_scope_revision(self.scope_revisions, revision)
        self.save()
        return result

    def get_scope_revision(
        self, run_id: str, revision: int
    ) -> AssessmentScopeRevision | None:
        return self.scope_revisions.get((run_id, revision))

    def list_scope_revisions(
        self, run_id: str
    ) -> list[AssessmentScopeRevision]:
        return [
            self.scope_revisions[key]
            for key in sorted(self.scope_revisions)
            if key[0] == run_id
        ]

    def get_active_scope_revision(
        self, run_id: str
    ) -> AssessmentScopeRevision | None:
        revision = self.scope_revision_heads.get(run_id)
        return self.get_scope_revision(run_id, revision) if revision is not None else None

    def set_active_scope_revision(
        self,
        run_id: str,
        revision: int,
        *,
        expected_revision: int | None,
    ) -> AssessmentScopeRevision:
        result = _set_scope_revision_head(
            self.scope_revisions,
            self.scope_revision_heads,
            run_id,
            revision,
            expected_revision=expected_revision,
        )
        self.save()
        return result

    def record_completion_ledger(
        self, ledger: RunCompletionLedger, *, repair: bool = False
    ) -> RunCompletionLedger:
        current = self.completion_ledgers.get(ledger.run_id)
        if current is not None:
            allowed = _ledger_metrics_repair_allowed(current, ledger)
            if repair and current.status == "COMPLETE":
                allowed = _ledger_repair_allowed(current, ledger)
            if not allowed:
                raise AssessmentRepositoryError(
                    f"run {ledger.run_id!r} already has a conflicting completion ledger"
                )
            if repair:
                ledger.finalized_at = current.finalized_at
                if current.to_dict() != ledger.to_dict():
                    self.completion_ledgers[ledger.run_id] = ledger
                    self.save()
                    return ledger
                return current
            if current.to_dict().get("metrics") != ledger.to_dict().get("metrics"):
                ledger.finalized_at = current.finalized_at
                self.completion_ledgers[ledger.run_id] = ledger
                self.save()
                return ledger
            return current
        self.completion_ledgers[ledger.run_id] = ledger
        self.save()
        return ledger

    def get_completion_ledger(
        self, run_id: str
    ) -> RunCompletionLedger | None:
        return self.completion_ledgers.get(run_id)

    def save(self) -> None:
        return None


class JsonAssessmentRepository:
    """Atomic JSON assessment store for explicit offline operation."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.l1_results: list[L1Result] = []
        self.l2_results: list[L2Result] = []
        self.decisions: list[ScreeningDecision] = []
        self.evaluations: list[EvaluationRecord] = []
        self.work_items: dict[tuple[str, str, str], AssessmentWorkItem] = {}
        self.assessment_results: list[AssessmentResult] = []
        self.protections: dict[tuple[str, str], RunProtection] = {}
        self.reconciliations: dict[str, RunReconciliation] = {}
        self.completion_ledgers: dict[str, RunCompletionLedger] = {}
        self.scope_revisions: dict[tuple[str, int], AssessmentScopeRevision] = {}
        self.scope_revision_heads: dict[str, int] = {}
        self._next_id = 1
        self._save_depth = 0
        self._load()

    @contextmanager
    def deferred_save(self):
        """Batch persistence for bulk writes so large scopes do not rewrite."""

        self._save_depth += 1
        try:
            yield
        finally:
            self._save_depth -= 1
            if self._save_depth == 0:
                self.save()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AssessmentRepositoryError(
                f"unable to read assessment store {self.path}: {exc}"
            ) from exc
        if not isinstance(raw, dict):
            raise AssessmentRepositoryError(
                f"assessment store {self.path} must contain a JSON object"
            )
        self.l1_results = [
            L1Result(**dict(item)) for item in raw.get("l1_results", [])
        ]
        self.l2_results = [
            L2Result(**dict(item)) for item in raw.get("l2_results", [])
        ]
        self.decisions = [
            ScreeningDecision(**dict(item))
            for item in raw.get("decisions", [])
        ]
        self.evaluations = [
            EvaluationRecord(**dict(item))
            for item in raw.get("evaluations", [])
        ]
        self.work_items = {
            (
                str(item["run_id"]),
                str(item["opportunity_id"]),
                str(item["stage"]),
            ): AssessmentWorkItem.from_dict(item)
            for item in raw.get("work_items", [])
        }
        self.assessment_results = [
            AssessmentResult.from_dict(item)
            for item in raw.get("assessment_results", [])
        ]
        self.protections = {
            (
                str(item["run_id"]),
                str(item["opportunity_id"]),
            ): RunProtection.from_dict(item)
            for item in raw.get("protections", [])
        }
        self.reconciliations = {
            str(item["run_id"]): RunReconciliation.from_dict(item)
            for item in raw.get("reconciliations", [])
        }
        self.completion_ledgers = {
            str(item["run_id"]): RunCompletionLedger.from_dict(item)
            for item in raw.get("completion_ledgers", [])
        }
        self.scope_revisions = {
            (str(item["run_id"]), int(item["revision"])): AssessmentScopeRevision.from_dict(item)
            for item in raw.get("scope_revisions", [])
        }
        self.scope_revision_heads = {
            str(item["run_id"]): int(item["revision"])
            for item in raw.get("scope_revision_heads", [])
        }
        ids = [
            int(item.id)
            for item in (
                *self.l1_results,
                *self.l2_results,
                *self.decisions,
                *self.evaluations,
            )
            if isinstance(item.id, int)
        ]
        ids.extend(
            int(item.assessment_id)
            for item in self.assessment_results
            if isinstance(item.assessment_id, int)
        )
        self._next_id = max([*ids, 0]) + 1

    def _assign(self, item: Any) -> Any:
        item.id = self._next_id
        self._next_id += 1
        return item

    def _assign_assessment_result(
        self, result: AssessmentResult
    ) -> AssessmentResult:
        if result.assessment_id is None:
            result.assessment_id = self._next_id
            self._next_id += 1
        return result

    def _replace_current(
        self,
        collection: list[Any],
        item: Any,
        scope: tuple[str, str, str],
    ) -> None:
        opportunity_id, candidate_id, policy_id = scope
        for existing in collection:
            if (
                existing.opportunity_id == opportunity_id
                and existing.candidate_id == candidate_id
                and existing.policy_id == policy_id
                and existing.is_current
            ):
                existing.is_current = False
                existing.superseded_by = item.id
        collection.append(item)

    def record_l1(self, result: L1Result) -> L1Result:
        self._assign(result)
        self._replace_current(
            self.l1_results,
            result,
            (result.opportunity_id, result.candidate_id, result.policy_id),
        )
        self.save()
        return result

    def record_l2(self, result: L2Result) -> L2Result:
        self._assign(result)
        self._replace_current(
            self.l2_results,
            result,
            (result.opportunity_id, result.candidate_id, result.policy_id),
        )
        self.save()
        return result

    def record_decision(self, decision: ScreeningDecision) -> ScreeningDecision:
        self._assign(decision)
        self._replace_current(
            self.decisions,
            decision,
            (decision.opportunity_id, decision.candidate_id, decision.policy_id),
        )
        self.save()
        return decision

    def record_evaluation(
        self,
        record: EvaluationRecord,
        dimensions: Sequence[Mapping[str, Any]] | None = None,
    ) -> EvaluationRecord:
        self._assign(record)
        if record.supersedes_id is not None:
            for existing in self.evaluations:
                if existing.id == record.supersedes_id:
                    existing.is_current = False
                    existing.superseded_by = record.id
        for existing in self.evaluations:
            if (
                existing.opportunity_id == record.opportunity_id
                and existing.candidate_id == record.candidate_id
                and existing.policy_id == record.policy_id
                and existing.stage == record.stage
                and existing.is_current
            ):
                existing.is_current = False
                existing.superseded_by = record.id
        self.evaluations.append(record)
        self.save()
        return record

    def current_l1(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> L1Result | None:
        for item in reversed(self.l1_results):
            if (
                item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
                and item.is_current
            ):
                return item
        return None

    def current_l2(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> L2Result | None:
        for item in reversed(self.l2_results):
            if (
                item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
                and item.is_current
            ):
                return item
        return None

    def current_decision(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> ScreeningDecision | None:
        for item in reversed(self.decisions):
            if (
                item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
                and item.is_current
            ):
                return item
        return None

    def current_evaluation(
        self,
        stage: str,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> EvaluationRecord | None:
        for item in reversed(self.evaluations):
            if (
                item.opportunity_id == opportunity_id
                and item.candidate_id == candidate_id
                and item.policy_id == policy_id
                and item.stage == stage
                and item.is_current
            ):
                return item
        return None

    def record_work_item(
        self, item: AssessmentWorkItem
    ) -> AssessmentWorkItem:
        self.work_items[(item.run_id, item.opportunity_id, item.stage)] = item
        self.save()
        return item

    def get_work_item(
        self, run_id: str, opportunity_id: str, stage: str
    ) -> AssessmentWorkItem | None:
        return self.work_items.get((run_id, opportunity_id, stage))

    def list_work_items(self, run_id: str) -> list[AssessmentWorkItem]:
        return sorted(
            (
                item
                for item in self.work_items.values()
                if item.run_id == run_id
            ),
            key=lambda item: (item.opportunity_id, item.stage),
        )

    def record_assessment_result(
        self, result: AssessmentResult
    ) -> AssessmentResult:
        self._assign_assessment_result(result)
        if result.is_current:
            current = self.current_assessment_result(
                result.opportunity_id,
                result.candidate_id,
                result.policy_id,
            )
            if (
                current is not None
                and current.assessment_id != result.assessment_id
            ):
                current.is_current = False
                result.supersedes_id = current.assessment_id
        self.assessment_results.append(result)
        self.save()
        return result

    def current_assessment_result(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> AssessmentResult | None:
        for result in reversed(self.assessment_results):
            if (
                result.opportunity_id == opportunity_id
                and result.candidate_id == candidate_id
                and result.policy_id == policy_id
                and result.is_current
            ):
                return result
        return None

    def list_assessment_results(
        self, opportunity_id: str
    ) -> list[AssessmentResult]:
        return sorted(
            (
                result
                for result in self.assessment_results
                if result.opportunity_id == opportunity_id
            ),
            key=lambda result: (
                result.assessment_id or 0,
                result.created_at,
            ),
        )

    def protect_assessment(
        self, protection: RunProtection
    ) -> RunProtection:
        self.protections[
            (protection.run_id, protection.opportunity_id)
        ] = protection
        self.save()
        return protection

    def list_protections(self, run_id: str) -> list[RunProtection]:
        return sorted(
            (
                protection
                for protection in self.protections.values()
                if protection.run_id == run_id
            ),
            key=lambda protection: protection.opportunity_id,
        )

    def record_reconciliation(
        self, reconciliation: RunReconciliation
    ) -> RunReconciliation:
        self.reconciliations[reconciliation.run_id] = reconciliation
        self.save()
        return reconciliation

    def get_reconciliation(
        self, run_id: str
    ) -> RunReconciliation | None:
        return self.reconciliations.get(run_id)

    def append_scope_revision(
        self, revision: AssessmentScopeRevision
    ) -> AssessmentScopeRevision:
        result = _append_scope_revision(self.scope_revisions, revision)
        self.save()
        return result

    def get_scope_revision(
        self, run_id: str, revision: int
    ) -> AssessmentScopeRevision | None:
        return self.scope_revisions.get((run_id, revision))

    def list_scope_revisions(
        self, run_id: str
    ) -> list[AssessmentScopeRevision]:
        return [
            self.scope_revisions[key]
            for key in sorted(self.scope_revisions)
            if key[0] == run_id
        ]

    def get_active_scope_revision(
        self, run_id: str
    ) -> AssessmentScopeRevision | None:
        revision = self.scope_revision_heads.get(run_id)
        return self.get_scope_revision(run_id, revision) if revision is not None else None

    def set_active_scope_revision(
        self,
        run_id: str,
        revision: int,
        *,
        expected_revision: int | None,
    ) -> AssessmentScopeRevision:
        result = _set_scope_revision_head(
            self.scope_revisions,
            self.scope_revision_heads,
            run_id,
            revision,
            expected_revision=expected_revision,
        )
        self.save()
        return result

    def record_completion_ledger(
        self, ledger: RunCompletionLedger, *, repair: bool = False
    ) -> RunCompletionLedger:
        current = self.completion_ledgers.get(ledger.run_id)
        if current is not None:
            allowed = _ledger_metrics_repair_allowed(current, ledger)
            if repair and current.status == "COMPLETE":
                allowed = _ledger_repair_allowed(current, ledger)
            if not allowed:
                raise AssessmentRepositoryError(
                    f"run {ledger.run_id!r} already has a conflicting completion ledger"
                )
            if repair:
                ledger.finalized_at = current.finalized_at
                if current.to_dict() != ledger.to_dict():
                    self.completion_ledgers[ledger.run_id] = ledger
                    self.save()
                    return ledger
                return current
            if current.to_dict().get("metrics") != ledger.to_dict().get("metrics"):
                ledger.finalized_at = current.finalized_at
                self.completion_ledgers[ledger.run_id] = ledger
                self.save()
                return ledger
            return current
        self.completion_ledgers[ledger.run_id] = ledger
        self.save()
        return ledger

    def get_completion_ledger(
        self, run_id: str
    ) -> RunCompletionLedger | None:
        return self.completion_ledgers.get(run_id)

    def save(self) -> None:
        if self._save_depth:
            return
        payload = {
            "l1_results": [item.to_dict() for item in self.l1_results],
            "l2_results": [item.to_dict() for item in self.l2_results],
            "decisions": [item.to_dict() for item in self.decisions],
            "evaluations": [item.to_dict() for item in self.evaluations],
            "work_items": [
                item.to_dict() for item in self.work_items.values()
            ],
            "assessment_results": [
                item.to_dict() for item in self.assessment_results
            ],
            "protections": [
                item.to_dict() for item in self.protections.values()
            ],
            "reconciliations": [
                item.to_dict() for item in self.reconciliations.values()
            ],
            "completion_ledgers": [
                item.to_dict() for item in self.completion_ledgers.values()
            ],
            "scope_revisions": [
                item.to_dict() for item in self.scope_revisions.values()
            ],
            "scope_revision_heads": [
                {"run_id": run_id, "revision": revision}
                for run_id, revision in self.scope_revision_heads.items()
            ],
        }
        temp_fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.", dir=self.path.parent
        )
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise


def _model_row(model_type: type, row: Mapping[str, Any], id_column: str) -> Any:
    """Build a domain model from a database row, mapping its primary key."""

    data = dict(row)
    if id_column in data:
        data["id"] = data.pop(id_column)
    if model_type is L2Result and "stage_outcome" in data:
        data["outcome"] = data.pop("stage_outcome")
    for key in ("evidence", "barrier_evidence"):
        if isinstance(data.get(key), str):
            data[key] = json.loads(data[key])
    for key in ("exclusion_reason_codes", "reason_codes"):
        value = data.get(key)
        if isinstance(value, str):
            data[key] = json.loads(value)
    valid_fields = {field.name for field in dataclasses.fields(model_type)}
    data = {key: value for key, value in data.items() if key in valid_fields}
    return model_type(**data)


class PostgresAssessmentRepository:
    """PostgreSQL normalized assessment rows on a shared pipeline connection."""

    def __init__(self, connection: Any) -> None:
        self.connection = connection

    def _require_connection(self) -> Any:
        if self.connection is None:
            raise AssessmentRepositoryError(
                "PostgreSQL assessment repository requires a connection"
            )
        return self.connection

    def _execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            return int(getattr(cursor, "rowcount", 0) or 0)
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def _returning(self, sql: str, params: Sequence[Any] = ()) -> int:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            row = cursor.fetchone()
            if row is None:
                raise AssessmentRepositoryError("assessment insert returned no id")
            return int(row[0])
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def _fetch_one(
        self, sql: str, params: Sequence[Any] = ()
    ) -> dict[str, Any] | None:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            row = cursor.fetchone()
            if row is None:
                return None
            return dict(
                zip(
                    [column.name for column in cursor.description],
                    row,
                )
            )
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def _fetch_all(
        self, sql: str, params: Sequence[Any] = ()
    ) -> list[dict[str, Any]]:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            names = [
                getattr(column, "name", None) or column[0]
                for column in cursor.description
            ]
            return [dict(zip(names, row)) for row in (cursor.fetchall() or [])]
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def _returning_row(
        self, sql: str, params: Sequence[Any] = ()
    ) -> dict[str, Any] | None:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            row = cursor.fetchone()
            if row is None:
                return None
            return dict(
                zip(
                    [column.name for column in cursor.description],
                    row,
                )
            )
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    @staticmethod
    def _json_value(value: Any) -> Any:
        if isinstance(value, str):
            return json.loads(value)
        return value

    @staticmethod
    def _timestamp_text(value: Any) -> str:
        if value is None:
            return ""
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    def _assessment_result_from_row(
        self, row: Mapping[str, Any]
    ) -> AssessmentResult:
        return AssessmentResult(
            assessment_id=int(row["assessment_id"]),
            opportunity_id=str(row["opportunity_id"]),
            candidate_id=str(row["candidate_id"]),
            policy_id=str(row["policy_id"]),
            assessment_status=str(row["assessment_status"]),
            assessment_outcome=row.get("assessment_outcome"),
            missing_information=list(
                self._json_value(row.get("missing_information")) or []
            ),
            evidence=dict(self._json_value(row.get("evidence")) or {}),
            assessed_at=self._timestamp_text(row.get("assessed_at")),
            supersedes_id=(
                int(row["supersedes_id"])
                if row.get("supersedes_id") is not None
                else None
            ),
            is_current=bool(row["is_current"]),
            created_at=self._timestamp_text(row.get("created_at")),
        )

    def _replace_scope(
        self,
        table: str,
        id_column: str,
        scope: tuple[str, str, str],
        insert_sql: str,
        params: tuple[Any, ...],
    ) -> int:
        """Insert a replacement using the migration-safe supersession order.

        The new row starts historical and points at the current row. The old
        row is then closed, and the new row is made current. Every immediate
        CHECK state remains valid.
        """

        connection = self._require_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                f"SELECT {id_column} FROM {table} "
                "WHERE opportunity_id = %s AND candidate_id = %s AND policy_id = %s "
                "AND is_current",
                scope,
            )
            row = cursor.fetchone()
        old_id = int(row[0]) if row is not None else None
        new_id = self._returning(
            insert_sql,
            params + (old_id is None, old_id),
        )
        if old_id is not None:
            self._execute(
                f"UPDATE {table} SET is_current = false, "
                f"superseded_by = %s WHERE {id_column} = %s",
                (new_id, old_id),
            )
            self._execute(
                f"UPDATE {table} SET is_current = true, "
                "superseded_by = NULL WHERE "
                f"{id_column} = %s",
                (new_id,),
            )
        return new_id

    def record_l1(self, result: L1Result) -> L1Result:
        new_id = self._replace_scope(
            "screening_l1_results",
            "l1_id",
            (result.opportunity_id, result.candidate_id, result.policy_id),
            "INSERT INTO screening_l1_results "
            "(opportunity_id, candidate_id, policy_id, result, rule_code, "
            "rule_version, evidence, confidence, processing_reason, "
            "review_required, is_current, superseded_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s) "
            "RETURNING l1_id",
            (
                result.opportunity_id,
                result.candidate_id,
                result.policy_id,
                result.result,
                result.rule_code or None,
                result.rule_version or None,
                _json(result.evidence),
                result.confidence or None,
                result.processing_reason or None,
                result.review_required,
            ),
        )
        result.id = new_id
        return result

    def record_l2(self, result: L2Result) -> L2Result:
        new_id = self._replace_scope(
            "screening_l2_results",
            "l2_id",
            (result.opportunity_id, result.candidate_id, result.policy_id),
            "INSERT INTO screening_l2_results "
            "(opportunity_id, candidate_id, policy_id, stage_outcome, "
            "exclusion_rule_id, exclusion_reason_codes, evidence, model, "
            "prompt_version, input_hash, output_hash, processing_reason, "
            "missing_information, retryable, review_required, is_current, "
            "superseded_by) "
            "VALUES (%s, %s, %s, %s, %s, %s::text[], %s::jsonb, %s, %s, "
            "%s, %s, %s, %s::jsonb, %s, %s, %s, %s) "
            "RETURNING l2_id",
            (
                result.opportunity_id,
                result.candidate_id,
                result.policy_id,
                result.outcome,
                result.exclusion_rule_id or None,
                result.exclusion_reason_codes,
                _json(result.evidence),
                result.model or None,
                result.prompt_version or None,
                result.input_hash or None,
                result.output_hash or None,
                result.processing_reason or None,
                _json(result.missing_information),
                result.retryable,
                result.review_required,
            ),
        )
        result.id = new_id
        return result

    def record_decision(self, decision: ScreeningDecision) -> ScreeningDecision:
        new_id = self._replace_scope(
            "screening_decisions",
            "decision_id",
            (decision.opportunity_id, decision.candidate_id, decision.policy_id),
            "INSERT INTO screening_decisions "
            "(opportunity_id, candidate_id, policy_id, final_outcome, l1_id, "
            "l2_id, derivation_rule, reason_codes, confidence, is_current, "
            "superseded_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s::text[], %s, %s, %s) "
            "RETURNING decision_id",
            (
                decision.opportunity_id,
                decision.candidate_id,
                decision.policy_id,
                decision.final_outcome,
                decision.l1_id,
                decision.l2_id or None,
                decision.derivation_rule,
                decision.reason_codes,
                decision.confidence or None,
            ),
        )
        decision.id = new_id
        return decision

    def record_evaluation(
        self,
        record: EvaluationRecord,
        dimensions: Sequence[Mapping[str, Any]] | None = None,
    ) -> EvaluationRecord:
        # Close any current row for the same stage before inserting a replacement.
        # The unique current-stage index makes insertion impossible while the old
        # row is still current; this also preserves supersession when a stage is
        # re-submitted without an explicit supersedes link.
        with self._require_connection().cursor() as cursor:
            cursor.execute(
                "SELECT evaluation_id FROM detailed_evaluations "
                "WHERE opportunity_id = %s AND candidate_id = %s AND policy_id = %s "
                "AND stage = %s AND is_current LIMIT 1",
                (
                    record.opportunity_id,
                    record.candidate_id,
                    record.policy_id,
                    record.stage,
                ),
            )
            row = cursor.fetchone()
        if row is not None:
            old_id = row[0]
            if record.supersedes_id is None:
                record.supersedes_id = old_id
            self._execute(
                "UPDATE detailed_evaluations SET is_current = false "
                "WHERE evaluation_id = %s AND is_current",
                (old_id,),
            )
        new_id = self._returning(
            "INSERT INTO detailed_evaluations "
            "(opportunity_id, candidate_id, policy_id, stage, version, "
            "is_current, is_final, finalization_status, supersedes_id, "
            "overall_suitability, recommendation, confidence, "
            "technical_alignment, experience_eligibility, experience_flexibility, "
            "employer_attribution, professional_summary, project_summary, "
            "explanation, key_gaps, evidence, dimensions, status, evaluated_at) "
            "VALUES (%s, %s, %s, %s, %s, true, %s, %s, %s, %s, %s, %s, %s, "
            "%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s) "
            "RETURNING evaluation_id",
            (
                record.opportunity_id,
                record.candidate_id,
                record.policy_id,
                record.stage,
                record.version,
                record.is_final,
                record.finalization_status,
                record.supersedes_id,
                record.overall_suitability,
                record.recommendation,
                record.confidence,
                record.technical_alignment,
                record.experience_eligibility,
                record.experience_flexibility,
                record.employer_attribution,
                record.professional_summary or None,
                record.project_summary or None,
                record.explanation or None,
                record.key_gaps or None,
                _json(record.evidence),
                _json(
                    dimensions
                    if dimensions is not None
                    else default_dimensions(record)
                ),
                record.status,
                record.evaluated_at or None,
            ),
        )
        record.id = new_id
        if record.supersedes_id is not None:
            self._execute(
                "UPDATE detailed_evaluations SET is_current = false "
                "WHERE evaluation_id = %s AND is_current",
                (record.supersedes_id,),
            )
        self._execute(
            "UPDATE detailed_evaluations SET is_current = false "
            "WHERE opportunity_id = %s AND candidate_id = %s AND policy_id = %s "
            "AND stage = %s AND is_current AND evaluation_id <> %s",
            (
                record.opportunity_id,
                record.candidate_id,
                record.policy_id,
                record.stage,
                new_id,
            ),
        )
        for dimension in default_dimensions(record) if dimensions is None else dimensions:
            self._execute(
                "INSERT INTO evaluation_dimensions "
                "(evaluation_id, dimension_name, category, rationale, evidence, "
                "confidence) VALUES (%s, %s, %s, %s, %s::jsonb, %s) "
                "ON CONFLICT (evaluation_id, dimension_name) DO UPDATE "
                "SET category = EXCLUDED.category, rationale = EXCLUDED.rationale, "
                "evidence = EXCLUDED.evidence, confidence = EXCLUDED.confidence",
                (
                    new_id,
                    dimension["dimension_name"],
                    dimension["category"],
                    dimension.get("rationale") or None,
                    _json(dimension.get("evidence") or {}),
                    dimension.get("confidence") or None,
                ),
            )
        return record

    def current_l1(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> L1Result | None:
        connection = self._require_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM screening_l1_results "
                "WHERE opportunity_id = %s AND candidate_id = %s AND policy_id = %s "
                "AND is_current ORDER BY l1_id DESC LIMIT 1",
                (opportunity_id, candidate_id, policy_id),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            row = {
                (getattr(column, "name", None) or column[0]): value
                for column, value in zip(cursor.description, row)
            }
        return _model_row(L1Result, row, "l1_id")

    def current_l2(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> L2Result | None:
        connection = self._require_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM screening_l2_results "
                "WHERE opportunity_id = %s AND candidate_id = %s AND policy_id = %s "
                "AND is_current ORDER BY l2_id DESC LIMIT 1",
                (opportunity_id, candidate_id, policy_id),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            row = {
                (getattr(column, "name", None) or column[0]): value
                for column, value in zip(cursor.description, row)
            }
        return _model_row(L2Result, row, "l2_id")

    def current_decision(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> ScreeningDecision | None:
        connection = self._require_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM screening_decisions "
                "WHERE opportunity_id = %s AND candidate_id = %s AND policy_id = %s "
                "AND is_current ORDER BY decision_id DESC LIMIT 1",
                (opportunity_id, candidate_id, policy_id),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            row = {
                (getattr(column, "name", None) or column[0]): value
                for column, value in zip(cursor.description, row)
            }
        return _model_row(ScreeningDecision, row, "decision_id")

    def current_evaluation(
        self,
        stage: str,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> EvaluationRecord | None:
        connection = self._require_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM detailed_evaluations "
                "WHERE opportunity_id = %s AND candidate_id = %s AND policy_id = %s "
                "AND stage = %s AND is_current ORDER BY evaluation_id DESC LIMIT 1",
                (opportunity_id, candidate_id, policy_id, stage),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            row = {
                (getattr(column, "name", None) or column[0]): value
                for column, value in zip(cursor.description, row)
            }
        return _model_row(EvaluationRecord, row, "evaluation_id")

    def record_work_item(
        self, item: AssessmentWorkItem
    ) -> AssessmentWorkItem:
        row = self._returning_row(
            """
            INSERT INTO assessment_work_items (
                run_id, opportunity_id, stage, status, attempt_count,
                last_error, blocked_reason, updated_at, completed_at,
                raw_listing_ids
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, now(), %s, %s::jsonb)
            ON CONFLICT (run_id, opportunity_id, stage) DO UPDATE SET
                status = EXCLUDED.status,
                attempt_count = EXCLUDED.attempt_count,
                last_error = EXCLUDED.last_error,
                blocked_reason = EXCLUDED.blocked_reason,
                raw_listing_ids = EXCLUDED.raw_listing_ids,
                updated_at = now(),
                completed_at = CASE
                    WHEN EXCLUDED.status IN ('ASSESSED', 'RESOLVED')
                        THEN EXCLUDED.completed_at
                    ELSE NULL
                END
            RETURNING updated_at, completed_at
            """,
            (
                item.run_id,
                item.opportunity_id,
                item.stage,
                item.status,
                item.attempt_count,
                item.last_error or None,
                item.blocked_reason or None,
                item.completed_at,
                _json(item.raw_listing_ids),
            ),
        )
        if row is None:
            raise AssessmentRepositoryError(
                "assessment work item upsert returned no row"
            )
        item.updated_at = self._timestamp_text(row["updated_at"])
        if item.status in {"ASSESSED", "RESOLVED"}:
            item.completed_at = self._timestamp_text(row["completed_at"])
        return item

    def get_work_item(
        self, run_id: str, opportunity_id: str, stage: str
    ) -> AssessmentWorkItem | None:
        row = self._fetch_one(
            "SELECT * FROM assessment_work_items "
            "WHERE run_id = %s AND opportunity_id = %s AND stage = %s",
            (run_id, opportunity_id, stage),
        )
        return self._work_item_from_row(row) if row else None

    def list_work_items(self, run_id: str) -> list[AssessmentWorkItem]:
        with self._require_connection().cursor() as cursor:
            cursor.execute(
                "SELECT * FROM assessment_work_items "
                "WHERE run_id = %s ORDER BY opportunity_id, stage",
                (run_id,),
            )
            columns = [
                getattr(column, "name", None) or column[0]
                for column in cursor.description
            ]
            rows = cursor.fetchall()
        return [
            self._work_item_from_row(dict(zip(columns, row)))
            for row in rows
        ]

    @staticmethod
    def _optional_timestamp_text(value: Any) -> str | None:
        if value is None:
            return None
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    @staticmethod
    def _work_item_from_row(row: Mapping[str, Any]) -> AssessmentWorkItem:
        return AssessmentWorkItem(
            run_id=str(row["run_id"]),
            opportunity_id=str(row["opportunity_id"]),
            stage=str(row["stage"]),
            status=str(row["status"]),
            attempt_count=int(row["attempt_count"]),
            last_error=str(row.get("last_error") or ""),
            blocked_reason=str(row.get("blocked_reason") or ""),
            updated_at=(
                row["updated_at"].isoformat()
                if hasattr(row["updated_at"], "isoformat")
                else str(row.get("updated_at") or "")
            ),
            completed_at=PostgresAssessmentRepository._optional_timestamp_text(
                row.get("completed_at")
            ),
            raw_listing_ids=list(
                PostgresAssessmentRepository._json_value(
                    row.get("raw_listing_ids")
                )
                or []
            ),
        )

    def record_assessment_result(
        self, result: AssessmentResult
    ) -> AssessmentResult:
        current = self.current_assessment_result(
            result.opportunity_id,
            result.candidate_id,
            result.policy_id,
        )
        supersedes_id = result.supersedes_id
        if (
            result.is_current
            and current is not None
            and current.assessment_id != result.assessment_id
        ):
            supersedes_id = current.assessment_id

        is_current = bool(result.is_current and supersedes_id is None)
        new_id = self._returning(
            """
            INSERT INTO assessment_results (
                opportunity_id, candidate_id, policy_id,
                assessment_status, assessment_outcome,
                missing_information, evidence, assessed_at,
                supersedes_id, is_current
            )
            VALUES (
                %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s
            )
            RETURNING assessment_id
            """,
            (
                result.opportunity_id,
                result.candidate_id,
                result.policy_id,
                result.assessment_status,
                result.assessment_outcome,
                _json(result.missing_information),
                _json(result.evidence),
                result.assessed_at or None,
                supersedes_id,
                is_current,
            ),
        )
        result.assessment_id = new_id
        if result.is_current and supersedes_id is not None:
            self._execute(
                "UPDATE assessment_results SET is_current = false "
                "WHERE assessment_id = %s",
                (supersedes_id,),
            )
            self._execute(
                "UPDATE assessment_results SET is_current = true "
                "WHERE assessment_id = %s",
                (new_id,),
            )
        return result

    def current_assessment_result(
        self,
        opportunity_id: str,
        candidate_id: str,
        policy_id: str,
    ) -> AssessmentResult | None:
        row = self._fetch_one(
            "SELECT * FROM assessment_results "
            "WHERE opportunity_id = %s AND candidate_id = %s "
            "AND policy_id = %s AND is_current "
            "ORDER BY assessment_id DESC LIMIT 1",
            (opportunity_id, candidate_id, policy_id),
        )
        return self._assessment_result_from_row(row) if row else None

    def list_assessment_results(
        self, opportunity_id: str
    ) -> list[AssessmentResult]:
        with self._require_connection().cursor() as cursor:
            cursor.execute(
                "SELECT * FROM assessment_results "
                "WHERE opportunity_id = %s "
                "ORDER BY assessment_id DESC",
                (opportunity_id,),
            )
            columns = [
                getattr(column, "name", None) or column[0]
                for column in cursor.description
            ]
            rows = cursor.fetchall()
        return [
            self._assessment_result_from_row(dict(zip(columns, row)))
            for row in rows
        ]

    def protect_assessment(
        self, protection: RunProtection
    ) -> RunProtection:
        row = self._returning_row(
            """
            INSERT INTO run_protections (
                run_id, opportunity_id, assessment_id, reason, created_at
            )
            VALUES (%s, %s, %s, %s, now())
            ON CONFLICT (run_id, opportunity_id) DO UPDATE SET
                assessment_id = EXCLUDED.assessment_id,
                reason = EXCLUDED.reason,
                created_at = now()
            RETURNING created_at
            """,
            (
                protection.run_id,
                protection.opportunity_id,
                protection.assessment_id,
                protection.reason,
            ),
        )
        if row is None:
            raise AssessmentRepositoryError(
                "assessment protection upsert returned no row"
            )
        protection.created_at = self._timestamp_text(row["created_at"])
        return protection

    def list_protections(self, run_id: str) -> list[RunProtection]:
        with self._require_connection().cursor() as cursor:
            cursor.execute(
                "SELECT * FROM run_protections "
                "WHERE run_id = %s ORDER BY opportunity_id",
                (run_id,),
            )
            columns = [
                getattr(column, "name", None) or column[0]
                for column in cursor.description
            ]
            rows = cursor.fetchall()
        return [
            RunProtection(
                run_id=str(row[columns.index("run_id")]),
                opportunity_id=str(row[columns.index("opportunity_id")]),
                assessment_id=(
                    int(row[columns.index("assessment_id")])
                    if row[columns.index("assessment_id")] is not None
                    else None
                ),
                reason=str(row[columns.index("reason")]),
                created_at=self._timestamp_text(
                    row[columns.index("created_at")]
                ),
            )
            for row in rows
        ]

    def record_reconciliation(
        self, reconciliation: RunReconciliation
    ) -> RunReconciliation:
        row = self._returning_row(
            """
            INSERT INTO run_reconciliations (
                run_id, declared_unique_count, preserved_count,
                newly_assessed_count, terminal_assessed_count,
                pending_count, failed_count, blocked_count,
                unresolved_identity_count, duplicate_nonjob_invalid_count,
                detailed_final_count, status, metrics, updated_at
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s::jsonb, now()
            )
            ON CONFLICT (run_id) DO UPDATE SET
                declared_unique_count = EXCLUDED.declared_unique_count,
                preserved_count = EXCLUDED.preserved_count,
                newly_assessed_count = EXCLUDED.newly_assessed_count,
                terminal_assessed_count = EXCLUDED.terminal_assessed_count,
                pending_count = EXCLUDED.pending_count,
                failed_count = EXCLUDED.failed_count,
                blocked_count = EXCLUDED.blocked_count,
                unresolved_identity_count = EXCLUDED.unresolved_identity_count,
                duplicate_nonjob_invalid_count =
                    EXCLUDED.duplicate_nonjob_invalid_count,
                detailed_final_count = EXCLUDED.detailed_final_count,
                status = EXCLUDED.status,
                metrics = EXCLUDED.metrics,
                updated_at = now()
            RETURNING updated_at
            """,
            (
                reconciliation.run_id,
                reconciliation.declared_unique_count,
                reconciliation.preserved_count,
                reconciliation.newly_assessed_count,
                reconciliation.terminal_assessed_count,
                reconciliation.pending_count,
                reconciliation.failed_count,
                reconciliation.blocked_count,
                reconciliation.unresolved_identity_count,
                reconciliation.duplicate_nonjob_invalid_count,
                reconciliation.detailed_final_count,
                reconciliation.status,
                _json(reconciliation.metrics),
            ),
        )
        if row is None:
            raise AssessmentRepositoryError(
                "reconciliation upsert returned no row"
            )
        reconciliation.updated_at = self._timestamp_text(row["updated_at"])
        return reconciliation

    def get_reconciliation(
        self, run_id: str
    ) -> RunReconciliation | None:
        row = self._fetch_one(
            "SELECT * FROM run_reconciliations WHERE run_id = %s",
            (run_id,),
        )
        if row is None:
            return None
        return RunReconciliation(
            run_id=str(row["run_id"]),
            declared_unique_count=int(row["declared_unique_count"]),
            preserved_count=int(row["preserved_count"]),
            newly_assessed_count=int(row["newly_assessed_count"]),
            terminal_assessed_count=int(row["terminal_assessed_count"]),
            pending_count=int(row["pending_count"]),
            failed_count=int(row["failed_count"]),
            blocked_count=int(row["blocked_count"]),
            unresolved_identity_count=int(
                row["unresolved_identity_count"]
            ),
            duplicate_nonjob_invalid_count=int(
                row["duplicate_nonjob_invalid_count"]
            ),
            detailed_final_count=int(row["detailed_final_count"]),
            status=str(row["status"]),
            metrics=dict(self._json_value(row.get("metrics")) or {}),
            updated_at=self._timestamp_text(row.get("updated_at")),
        )

    def append_scope_revision(
        self, revision: AssessmentScopeRevision
    ) -> AssessmentScopeRevision:
        connection = self._require_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT run_id FROM run_reconciliations WHERE run_id = %s FOR UPDATE",
                (revision.run_id,),
            )
            if cursor.fetchone() is None:
                raise AssessmentRepositoryError("scope revision requires a prepared reconciliation")
        existing = self.get_scope_revision(revision.run_id, revision.revision)
        if existing is not None:
            left, right = existing.to_dict(), revision.to_dict()
            left.pop("created_at", None)
            right.pop("created_at", None)
            if left == right:
                return existing
            raise AssessmentRepositoryError("scope revision is immutable")
        history = self.list_scope_revisions(revision.run_id)
        expected_revision = max((item.revision for item in history), default=-1) + 1
        if revision.revision != expected_revision:
            raise AssessmentRepositoryError("scope revision sequence is not contiguous")
        if history and revision.parent_scope_id != history[-1].scope_id:
            raise AssessmentRepositoryError("scope revision parent does not match history head")
        self._execute(
            """
            INSERT INTO assessment_scope_revisions (
                run_id, revision, revision_kind, scope_id, parent_scope_id,
                raw_batch_fingerprint, context_fingerprint, candidate_id, policy_id,
                raw_listing_ids, opportunity_ids, raw_listing_provenance,
                raw_record_fingerprints, l1_rows, scope_snapshot, reason
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb, %s::jsonb,
                %s::jsonb, %s
            )
            """,
            (
                revision.run_id,
                revision.revision,
                revision.revision_kind,
                revision.scope_id,
                revision.parent_scope_id or None,
                revision.raw_batch_fingerprint,
                revision.context_fingerprint,
                revision.candidate_id,
                revision.policy_id,
                _json(revision.raw_listing_ids),
                _json(revision.opportunity_ids),
                _json(revision.raw_listing_provenance),
                _json(revision.raw_record_fingerprints),
                _json(revision.l1_rows),
                _json(revision.scope_snapshot),
                revision.reason,
            ),
        )
        stored = self.get_scope_revision(revision.run_id, revision.revision)
        if stored is None:
            raise AssessmentRepositoryError("scope revision insert did not return a row")
        return stored

    def get_scope_revision(
        self, run_id: str, revision: int
    ) -> AssessmentScopeRevision | None:
        row = self._fetch_one(
            "SELECT * FROM assessment_scope_revisions WHERE run_id = %s AND revision = %s",
            (run_id, revision),
        )
        return AssessmentScopeRevision.from_dict(row) if row is not None else None

    def list_scope_revisions(
        self, run_id: str
    ) -> list[AssessmentScopeRevision]:
        rows = self._fetch_all(
            "SELECT * FROM assessment_scope_revisions WHERE run_id = %s ORDER BY revision",
            (run_id,),
        )
        return [AssessmentScopeRevision.from_dict(row) for row in rows]

    def get_active_scope_revision(
        self, run_id: str
    ) -> AssessmentScopeRevision | None:
        row = self._fetch_one(
            """
            SELECT revision.*
            FROM assessment_scope_revision_heads AS head
            JOIN assessment_scope_revisions AS revision
              ON revision.run_id = head.run_id AND revision.revision = head.revision
            WHERE head.run_id = %s
            """,
            (run_id,),
        )
        return AssessmentScopeRevision.from_dict(row) if row is not None else None

    def set_active_scope_revision(
        self,
        run_id: str,
        revision: int,
        *,
        expected_revision: int | None,
    ) -> AssessmentScopeRevision:
        connection = self._require_connection()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT run_id FROM run_reconciliations WHERE run_id = %s FOR UPDATE",
                (run_id,),
            )
            if cursor.fetchone() is None:
                raise AssessmentRepositoryError("scope head requires a prepared reconciliation")
            cursor.execute(
                "SELECT revision FROM assessment_scope_revision_heads WHERE run_id = %s FOR UPDATE",
                (run_id,),
            )
            row = cursor.fetchone()
        current = int(row[0]) if row is not None else None
        if current == revision:
            active = self.get_scope_revision(run_id, revision)
            if active is None:
                raise AssessmentRepositoryError("active scope revision is missing")
            return active
        if current != expected_revision:
            raise AssessmentRepositoryError("active scope revision changed")
        target = self.get_scope_revision(run_id, revision)
        if target is None:
            raise AssessmentRepositoryError("scope revision does not exist")
        expected_next = 0 if current is None else current + 1
        if revision != expected_next:
            raise AssessmentRepositoryError("scope revision head cannot skip history")
        if current is None:
            self._execute(
                "INSERT INTO assessment_scope_revision_heads (run_id, revision) VALUES (%s, %s)",
                (run_id, revision),
            )
        else:
            updated = self._execute(
                "UPDATE assessment_scope_revision_heads SET revision = %s, updated_at = now() "
                "WHERE run_id = %s AND revision = %s",
                (revision, run_id, current),
            )
            if updated != 1:
                raise AssessmentRepositoryError("active scope revision changed")
        return target

    def record_completion_ledger(
        self, ledger: RunCompletionLedger, *, repair: bool = False
    ) -> RunCompletionLedger:
        # Migration 0008 exposes one JSONB document, dimensions. Keep the
        # ledger's metrics in that same document so the committed row remains
        # complete without altering the applied migration schema.
        dimensions_payload = {
            "status": ledger.dimensions,
            "metrics": ledger.metrics,
        }
        row = self._returning_row(
            """
            INSERT INTO run_completion_ledgers (
                run_id, status, declared_unique_count, preserved_count,
                newly_assessed_count, terminal_assessed_count, pending_count,
                failed_count, blocked_count, unresolved_identity_count,
                duplicate_nonjob_invalid_count, detailed_final_count,
                assessment_status, dimensions, run_summary
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s::jsonb, %s
            )
            ON CONFLICT (run_id) DO NOTHING
            RETURNING finalized_at
            """,
            (
                ledger.run_id, ledger.status, ledger.declared_unique_count,
                ledger.preserved_count, ledger.newly_assessed_count,
                ledger.terminal_assessed_count, ledger.pending_count,
                ledger.failed_count, ledger.blocked_count,
                ledger.unresolved_identity_count,
                ledger.duplicate_nonjob_invalid_count,
                ledger.detailed_final_count, ledger.assessment_status,
                _json(dimensions_payload), ledger.run_summary,
            ),
        )
        if row is None:
            current = self.get_completion_ledger(ledger.run_id)
            if current is None:
                raise AssessmentRepositoryError(
                    f"run {ledger.run_id!r} has no completion ledger to repair"
                )
            allowed = _ledger_metrics_repair_allowed(current, ledger)
            if repair and current.status == "COMPLETE":
                allowed = _ledger_repair_allowed(current, ledger)
            if not allowed:
                raise AssessmentRepositoryError(
                    f"run {ledger.run_id!r} already has a conflicting completion ledger"
                )
            if repair:
                ledger.finalized_at = current.finalized_at
                if current.to_dict() != ledger.to_dict():
                    updated = self._returning_row(
                        """
                        UPDATE run_completion_ledgers
                        SET preserved_count = %s,
                            newly_assessed_count = %s,
                            terminal_assessed_count = %s,
                            dimensions = %s::jsonb
                        WHERE run_id = %s
                        RETURNING finalized_at
                        """,
                        (
                            ledger.preserved_count,
                            ledger.newly_assessed_count,
                            ledger.terminal_assessed_count,
                            _json(dimensions_payload),
                            ledger.run_id,
                        ),
                    )
                    if updated is None:
                        raise AssessmentRepositoryError(
                            f"run {ledger.run_id!r} completion ledger repair failed"
                        )
                    ledger.finalized_at = self._timestamp_text(
                        updated["finalized_at"]
                    )
                    return ledger
                return current
            if current.to_dict().get("metrics") != ledger.to_dict().get("metrics"):
                updated = self._returning_row(
                    """
                    UPDATE run_completion_ledgers
                    SET dimensions = %s::jsonb
                    WHERE run_id = %s
                    RETURNING finalized_at
                    """,
                    (
                        _json(
                            {
                                "status": ledger.dimensions,
                                "metrics": ledger.metrics,
                            }
                        ),
                        ledger.run_id,
                    ),
                )
                if updated is None:
                    raise AssessmentRepositoryError(
                        f"run {ledger.run_id!r} completion ledger metrics refresh failed"
                    )
                ledger.finalized_at = self._timestamp_text(updated["finalized_at"])
                return ledger
            return current
        ledger.finalized_at = self._timestamp_text(row["finalized_at"])
        return ledger

    def get_completion_ledger(
        self, run_id: str
    ) -> RunCompletionLedger | None:
        row = self._fetch_one(
            "SELECT * FROM run_completion_ledgers WHERE run_id = %s",
            (run_id,),
        )
        if row is None:
            return None
        raw_dimensions = dict(self._json_value(row.get("dimensions")) or {})
        if (
            "status" in raw_dimensions
            and "metrics" in raw_dimensions
            and set(raw_dimensions) <= {"status", "metrics"}
        ):
            dimensions = dict(raw_dimensions.get("status") or {})
            metrics = dict(raw_dimensions.get("metrics") or {})
        else:
            dimensions = raw_dimensions
            metrics = {}
        return RunCompletionLedger(
            run_id=str(row["run_id"]),
            status=str(row["status"]),
            finalized_at=self._timestamp_text(row.get("finalized_at")),
            declared_unique_count=int(row["declared_unique_count"]),
            preserved_count=int(row["preserved_count"]),
            newly_assessed_count=int(row["newly_assessed_count"]),
            terminal_assessed_count=int(row["terminal_assessed_count"]),
            pending_count=int(row["pending_count"]),
            failed_count=int(row["failed_count"]),
            blocked_count=int(row["blocked_count"]),
            unresolved_identity_count=int(row["unresolved_identity_count"]),
            duplicate_nonjob_invalid_count=int(
                row["duplicate_nonjob_invalid_count"]
            ),
            detailed_final_count=int(row["detailed_final_count"]),
            assessment_status=str(row["assessment_status"]),
            dimensions=dimensions,
            metrics=metrics,
            run_summary=str(row.get("run_summary") or ""),
        )

    def save(self) -> None:
        return None