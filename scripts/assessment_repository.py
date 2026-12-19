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
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from .evaluation import EvaluationRecord
from .screening import L1Result, L2Result, ScreeningDecision


class AssessmentRepositoryError(RuntimeError):
    """Raised when assessment persistence cannot satisfy its invariants."""


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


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
    def save(self) -> None: ...


class InMemoryAssessmentRepository:
    """In-memory normalized assessment store for offline tests."""

    def __init__(self) -> None:
        self.l1_results: list[L1Result] = []
        self.l2_results: list[L2Result] = []
        self.decisions: list[ScreeningDecision] = []
        self.evaluations: list[EvaluationRecord] = []
        self._next_id = 1

    def _assign(self, item: Any) -> Any:
        item.id = self._next_id
        self._next_id += 1
        return item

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
        self._next_id = 1
        self._load()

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
        ids = [int(item.id) for item in (
            *self.l1_results,
            *self.l2_results,
            *self.decisions,
            *self.evaluations,
        ) if isinstance(item.id, int)]
        self._next_id = max([*ids, 0]) + 1

    def _assign(self, item: Any) -> Any:
        item.id = self._next_id
        self._next_id += 1
        return item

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

    def save(self) -> None:
        payload = {
            "l1_results": [item.to_dict() for item in self.l1_results],
            "l2_results": [item.to_dict() for item in self.l2_results],
            "decisions": [item.to_dict() for item in self.decisions],
            "evaluations": [item.to_dict() for item in self.evaluations],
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
            "is_current, superseded_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s) "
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
            "prompt_version, input_hash, output_hash, is_current, superseded_by) "
            "VALUES (%s, %s, %s, %s, %s, %s::text[], %s::jsonb, %s, %s, %s, "
            "%s, %s, %s) "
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

    def save(self) -> None:
        return None