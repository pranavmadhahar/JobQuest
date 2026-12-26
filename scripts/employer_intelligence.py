"""Employer Intelligence persistence.

The research adapter in :mod:`scripts.research_verification_adapters` defines
the validated evidence contract.  This module persists that contract to the
existing ``employers``, ``opportunity_employers`` and ``employer_research``
tables.  It deliberately does not read or write screening, assessment or run
completion rows: Employer Intelligence is additive evidence for existing
opportunities.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

try:
    from .jobquest_db import close, connect, transaction
    from .research_verification_adapters import build_research_evidence
except ImportError:  # pragma: no cover - direct script execution
    from scripts.jobquest_db import close, connect, transaction
    from scripts.research_verification_adapters import build_research_evidence


class EmployerIntelligenceError(ValueError):
    """Raised when Employer Intelligence input or persistence is invalid."""


class _EvidenceSource:
    """Adapter source that returns one pre-collected research record."""

    def __init__(self, evidence: Mapping[str, Any]) -> None:
        self._evidence = evidence

    def research(self, opportunity: Mapping[str, Any]) -> Mapping[str, Any]:
        return self._evidence


def _row_dict(cursor: Any, row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    if hasattr(row, "keys"):
        return dict(row)
    description = getattr(cursor, "description", None) or []
    names = [getattr(column, "name", column[0]) for column in description]
    return dict(zip(names, row))


def _fetch_one(
    connection: Any,
    sql: str,
    params: Sequence[Any] = (),
) -> dict[str, Any] | None:
    cursor = connection.cursor()
    try:
        cursor.execute(sql, params)
        return _row_dict(cursor, cursor.fetchone())
    finally:
        close_cursor = getattr(cursor, "close", None)
        if callable(close_cursor):
            close_cursor()


def _fetch_all(
    connection: Any,
    sql: str,
    params: Sequence[Any] = (),
) -> list[dict[str, Any]]:
    cursor = connection.cursor()
    try:
        cursor.execute(sql, params)
        rows = cursor.fetchall() or []
        converted: list[dict[str, Any]] = []
        for row in rows:
            item = _row_dict(cursor, row)
            if item is not None:
                converted.append(item)
        return converted
    finally:
        close_cursor = getattr(cursor, "close", None)
        if callable(close_cursor):
            close_cursor()


def _execute(
    connection: Any,
    sql: str,
    params: Sequence[Any] = (),
) -> int:
    cursor = connection.cursor()
    try:
        cursor.execute(sql, params)
        return int(getattr(cursor, "rowcount", 0) or 0)
    finally:
        close_cursor = getattr(cursor, "close", None)
        if callable(close_cursor):
            close_cursor()


def _json(value: Any) -> str:
    if isinstance(value, Mapping):
        value = dict(value)
    return json.dumps(value, sort_keys=True, default=str)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _require_text(value: Any, label: str) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        raise EmployerIntelligenceError(f"{label} is required")
    return text


def _dedupe(values: Sequence[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _enrich_record(
    opportunity: Mapping[str, Any],
    raw: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate, normalize and preserve source/access/uncertainty metadata."""

    record = dict(
        build_research_evidence(
            opportunity,
            _EvidenceSource(raw),
            triggers=["employer_intelligence"],
            max_attempts=1,
            initial_delay=0,
            sleep=lambda _delay: None,
        )
    )
    findings = dict(record.get("findings") or {})
    record["findings"] = findings

    raw_sources = raw.get("sources") or raw.get("source_urls") or []
    source_metadata: dict[str, dict[str, Any]] = {}
    if isinstance(raw_sources, Mapping):
        raw_sources = [raw_sources]
    if isinstance(raw_sources, (list, tuple)):
        for item in raw_sources:
            if isinstance(item, Mapping):
                url = str(
                    item.get("url")
                    or item.get("source_url")
                    or item.get("link")
                    or ""
                ).strip()
                if url:
                    source_metadata[url] = dict(item)
            elif isinstance(item, str):
                url = item.strip()
                if url:
                    source_metadata[url] = {}

    details = [
        dict(detail)
        for detail in findings.get("source_details", [])
        if isinstance(detail, Mapping)
    ]
    findings["source_details"] = details
    for detail in details:
        if not isinstance(detail, Mapping):
            continue
        meta = source_metadata.get(str(detail.get("url", "")), {})
        for key in (
            "title",
            "source_type",
            "accessed_at",
            "published_at",
            "notes",
            "uncertainty",
            "limitations",
        ):
            if key in meta and meta[key] not in (None, ""):
                detail[key] = meta[key]

    uncertainty = raw.get("uncertainty") or (
        "Employer research is limited to the sources listed; "
        "absence of a source is not evidence of employer policy."
    )
    role_match = raw.get("role_match") or (
        "Employer-level and closest-role evidence only; exact "
        "requisition/currentness may be unconfirmed."
    )
    research_scope = raw.get("research_scope") or (
        "Focused employer and role research for the existing opportunity."
    )
    accessed_at = raw.get("research_accessed_at")

    metadata = {
        "prepared_at": _now().isoformat(),
        "research_started_at": raw.get("research_started_at"),
        "research_completed_at": raw.get("research_completed_at"),
        "accessed_at": accessed_at,
        "method": raw.get("research_method") or "web_search/web_extract/browser",
        "scope": research_scope,
        "role_match": role_match,
        "uncertainty": uncertainty,
        "limitations": list(record.get("limitations", [])),
        "source_count": len(record.get("sources", [])),
        "source_urls": list(record.get("sources", [])),
    }
    record["research_metadata"] = metadata
    findings["research_metadata"] = metadata
    findings["uncertainty"] = uncertainty
    findings["role_match"] = role_match
    findings["research_scope"] = research_scope
    record["findings"] = findings
    record["limitations"] = _dedupe(
        list(record.get("limitations", [])) + list(raw.get("limitations", []))
    )
    return record


def _fetch_run(connection: Any, run_id: str) -> dict[str, Any] | None:
    return _fetch_one(
        connection,
        """
        SELECT run_id, candidate_id, policy_id, status, current_stage, finished_at
        FROM runs
        WHERE run_id = %s
        """,
        (run_id,),
    )


def _fetch_opportunity(connection: Any, opportunity_id: str) -> dict[str, Any] | None:
    return _fetch_one(
        connection,
        """
        SELECT opportunity_id, job_title, company, canonical_url, location,
               work_mode, employment_type, experience_required
        FROM opportunities
        WHERE opportunity_id = %s
        """,
        (opportunity_id,),
    )


def _fetch_current_l2(connection: Any, opportunity_id: str) -> dict[str, Any] | None:
    return _fetch_one(
        connection,
        """
        SELECT l2_id, opportunity_id, stage_outcome, is_current
        FROM screening_l2_results
        WHERE opportunity_id = %s AND is_current = true
        ORDER BY l2_id DESC
        LIMIT 1
        """,
        (opportunity_id,),
    )


def _fetch_current_decision(connection: Any, opportunity_id: str) -> dict[str, Any] | None:
    return _fetch_one(
        connection,
        """
        SELECT decision_id, opportunity_id, final_outcome, is_current
        FROM screening_decisions
        WHERE opportunity_id = %s AND is_current = true
        ORDER BY decision_id DESC
        LIMIT 1
        """,
        (opportunity_id,),
    )


def _fetch_l2_work_item(
    connection: Any,
    run_id: str,
    opportunity_id: str,
) -> dict[str, Any] | None:
    return _fetch_one(
        connection,
        """
        SELECT run_id, opportunity_id, stage, status, attempt_count, completed_at
        FROM assessment_work_items
        WHERE run_id = %s AND opportunity_id = %s AND stage = 'L2'
        ORDER BY attempt_count DESC
        LIMIT 1
        """,
        (run_id, opportunity_id),
    )


def _upsert_employer(
    connection: Any,
    normalized: Mapping[str, Any],
    opportunity: Mapping[str, Any],
) -> int:
    name = _require_text(normalized.get("employer"), "employer")
    attribution = _require_text(
        normalized.get("employer_attribution"), "employer_attribution"
    )
    website = normalized.get("company_website") or None
    evidence = {
        "source": "employer_intelligence",
        "opportunity_ids": [opportunity["opportunity_id"]],
        "job_titles": [opportunity["job_title"]],
        "attribution": attribution,
        "website": website,
        "research_status": "completed",
        "source_urls": list(normalized.get("sources", [])),
        "limitations": list(normalized.get("limitations", [])),
        "updated_at": _now().isoformat(),
    }
    existing = _fetch_one(
        connection,
        """
        SELECT employer_id
        FROM employers
        WHERE name = %s
          AND website IS NOT DISTINCT FROM %s
          AND entity_type = %s
        """,
        (name, website, attribution),
    )
    if existing is not None:
        _execute(
            connection,
            """
            UPDATE employers
            SET evidence = COALESCE(evidence, '{}'::jsonb) || %s::jsonb
            WHERE employer_id = %s
            """,
            (_json(evidence), existing["employer_id"]),
        )
        return int(existing["employer_id"])

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO employers (name, entity_type, website, evidence)
            VALUES (%s, %s, %s, %s::jsonb)
            RETURNING employer_id
            """,
            (name, attribution, website, _json(evidence)),
        )
        row = cursor.fetchone()
        if row is None:
            raise EmployerIntelligenceError("employer insert returned no ID")
        return int(row[0])
    finally:
        close_cursor = getattr(cursor, "close", None)
        if callable(close_cursor):
            close_cursor()


def _persist_research(
    connection: Any,
    normalized: Mapping[str, Any],
) -> int:
    opportunity_id = _require_text(
        normalized.get("opportunity_id"), "opportunity_id"
    )
    findings = _json(normalized.get("findings", {}))
    sources = _json(list(normalized.get("sources", [])))
    limitations_text = " | ".join(_dedupe(list(normalized.get("limitations", []))))
    now = _now()

    existing = _fetch_one(
        connection,
        """
        SELECT research_id
        FROM employer_research
        WHERE opportunity_id = %s
        ORDER BY research_id DESC
        LIMIT 1
        """,
        (opportunity_id,),
    )
    if existing is not None:
        cursor = connection.cursor()
        try:
            cursor.execute(
                """
                UPDATE employer_research
                SET trigger = %s,
                    status = %s,
                    findings = %s::jsonb,
                    sources = %s::jsonb,
                    employer_flexibility_evidence = %s,
                    experience_alternatives_evidence = %s,
                    contrary = %s,
                    limitations = %s,
                    started_at = %s,
                    completed_at = %s,
                    error = NULL
                WHERE research_id = %s
                RETURNING research_id
                """,
                (
                    "employer_intelligence",
                    "completed",
                    findings,
                    sources,
                    normalized.get("employer_flexibility_evidence"),
                    normalized.get("experience_alternatives_evidence"),
                    bool(normalized.get("contrary", False)),
                    limitations_text,
                    now,
                    now,
                    existing["research_id"],
                ),
            )
            row = cursor.fetchone()
            if row is None:
                raise EmployerIntelligenceError(
                    "employer_research update returned no ID"
                )
            return int(row[0])
        finally:
            close_cursor = getattr(cursor, "close", None)
            if callable(close_cursor):
                close_cursor()

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            INSERT INTO employer_research (
                opportunity_id, trigger, status, findings, sources,
                employer_flexibility_evidence, experience_alternatives_evidence,
                contrary, limitations, started_at, completed_at, error
            )
            VALUES (
                %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s, %s, NULL
            )
            RETURNING research_id
            """,
            (
                opportunity_id,
                "employer_intelligence",
                "completed",
                findings,
                sources,
                normalized.get("employer_flexibility_evidence"),
                normalized.get("experience_alternatives_evidence"),
                bool(normalized.get("contrary", False)),
                limitations_text,
                now,
                now,
            ),
        )
        row = cursor.fetchone()
        if row is None:
            raise EmployerIntelligenceError("employer_research insert returned no ID")
        return int(row[0])
    finally:
        close_cursor = getattr(cursor, "close", None)
        if callable(close_cursor):
            close_cursor()


def _upsert_opportunity_employer(
    connection: Any,
    opportunity_id: str,
    employer_id: int,
    research_id: int,
    role: str,
) -> None:
    _execute(
        connection,
        """
        INSERT INTO opportunity_employers (
            opportunity_id, employer_id, role, is_primary, attribution_record_id
        )
        VALUES (%s, %s, %s, true, %s)
        ON CONFLICT (opportunity_id, employer_id) DO UPDATE SET
            role = EXCLUDED.role,
            is_primary = EXCLUDED.is_primary,
            attribution_record_id = EXCLUDED.attribution_record_id
        """,
        (opportunity_id, employer_id, role, str(research_id)),
    )


def persist_employer_intelligence(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Persist validated Employer Intelligence records for an existing run.

    The operation reads only the run/opportunity/screening rows needed to
    prove scope and current assessment state, then writes only
    ``employers``, ``opportunity_employers`` and ``employer_research``.
    """

    if not isinstance(payload, Mapping):
        raise EmployerIntelligenceError("payload must be an object")

    run_id = _require_text(payload.get("run_id"), "run_id")
    raw_records = payload.get("research")
    if isinstance(raw_records, Mapping):
        raw_records = list(raw_records.values())
    if not isinstance(raw_records, (list, tuple)) or not raw_records:
        raise EmployerIntelligenceError("research must be a non-empty list")

    connection = connect()
    try:
        with transaction(connection):
            run = _fetch_run(connection, run_id)
            if run is None:
                raise EmployerIntelligenceError(f"run not found: {run_id}")
            if run["status"] not in {"Completed", "Partial"}:
                raise EmployerIntelligenceError(
                    f"run {run_id} has unsupported status {run['status']!r}"
                )

            prepared: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
            for index, raw in enumerate(raw_records):
                if not isinstance(raw, Mapping):
                    raise EmployerIntelligenceError(
                        f"research[{index}] must be an object"
                    )
                opportunity_id = _require_text(
                    raw.get("opportunity_id"), f"research[{index}].opportunity_id"
                )
                opportunity = _fetch_opportunity(connection, opportunity_id)
                if opportunity is None:
                    raise EmployerIntelligenceError(
                        f"opportunity not found: {opportunity_id}"
                    )
                work_item = _fetch_l2_work_item(connection, run_id, opportunity_id)
                if work_item is None or work_item["status"] != "ASSESSED":
                    raise EmployerIntelligenceError(
                        f"L2 work item is not ASSESSED for {run_id}/{opportunity_id}"
                    )
                if _fetch_current_l2(connection, opportunity_id) is None:
                    raise EmployerIntelligenceError(
                        f"no current L2 result for {opportunity_id}"
                    )
                if _fetch_current_decision(connection, opportunity_id) is None:
                    raise EmployerIntelligenceError(
                        f"no current screening decision for {opportunity_id}"
                    )

                normalized = _enrich_record(opportunity, raw)
                prepared.append((normalized, opportunity, work_item))

            results: list[dict[str, Any]] = []
            for normalized, opportunity, work_item in prepared:
                employer_id = _upsert_employer(connection, normalized, opportunity)
                research_id = _persist_research(connection, normalized)
                _upsert_opportunity_employer(
                    connection,
                    opportunity["opportunity_id"],
                    employer_id,
                    research_id,
                    opportunity["job_title"],
                )
                results.append(
                    {
                        "opportunity_id": opportunity["opportunity_id"],
                        "run_id": run_id,
                        "l2_work_item_stage": work_item["stage"],
                        "l2_work_item_status": work_item["status"],
                        "employer": normalized.get("employer"),
                        "employer_id": employer_id,
                        "research_id": research_id,
                        "employer_attribution": normalized.get(
                            "employer_attribution"
                        ),
                        "company_website": normalized.get("company_website"),
                        "employer_flexibility_evidence": normalized.get(
                            "employer_flexibility_evidence"
                        ),
                        "experience_alternatives_evidence": normalized.get(
                            "experience_alternatives_evidence"
                        ),
                        "contrary": bool(normalized.get("contrary", False)),
                        "sources": list(normalized.get("sources", [])),
                        "limitations": list(normalized.get("limitations", [])),
                        "summary": normalized.get("findings", {}).get("summary"),
                        "status": "completed",
                    }
                )

            return {
                "ok": True,
                "run_id": run_id,
                "count": len(results),
                "records": results,
                "limitations": [
                    "Employer Intelligence does not change screening, "
                    "assessment or completion records.",
                ],
            }
    finally:
        close(connection)