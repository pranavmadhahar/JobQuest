"""Offline validation of the PostgreSQL repository SQL surface.

No database is created or contacted. A deterministic fake connection records
statements and returns rows for the repository's own SQL so the SQL wiring,
parameter order, and coverage counts can be exercised without a persistent
PostgreSQL instance.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from scripts.opportunity_repository import (
    PostgresOpportunityRepository,
    RepositoryError,
)
from scripts.llm_calls import LLMCallLedger
from scripts.verification import URLAttempt
from scripts.pipeline import PipelineDependencies, run_pipeline
from scripts.run_checkpoint import (
    InMemoryRunCheckpointRepository,
    PostgresRunCheckpointRepository,
    checkpoint_payload,
)


class FakeCursor:
    def __init__(self, connection: "FakeConnection") -> None:
        self.connection = connection
        self._one: Any = None
        self._all: list[dict[str, Any]] = []
        self.rowcount = 0
        self.description: list[Any] = []

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        stripped = " ".join(sql.split())
        self._one = None
        self._all = []
        self.rowcount = 0

        if stripped.startswith("SELECT raw_listing_id FROM raw_listings WHERE ingest_key"):
            row = self.connection.raw_by_ingest.get(params[0])
            self._one = row
        elif stripped.startswith(
            "SELECT raw_listing_id, identity_status, linked_opportunity_id"
        ):
            row = self.connection.raw_by_ingest.get(params[0])
            self._one = row
        elif stripped.startswith("UPDATE raw_listings SET"):
            if "identity_status = 'linked'" in stripped:
                row = self.connection.raw_by_id.get(params[-1])
                if row:
                    row["identity_status"] = "linked"
                    row["linked_opportunity_id"] = params[-2]
                    self.rowcount = 1
            elif "identity_status = 'ambiguous'" in stripped:
                row = self.connection.raw_by_id.get(params[-1])
                if row:
                    row["identity_status"] = "ambiguous"
                    row["linked_opportunity_id"] = None
                    self.rowcount = 1
            else:
                # A raw-listing upsert UPDATE preserves identity linkage; the
                # fake must not reset columns that the real SQL leaves alone.
                row = self.connection.raw_by_id.get(params[-1])
                if row:
                    self.rowcount = 1
        elif stripped.startswith(
            "SELECT raw_listing_id, ingest_key, source_id, source_posting_id,"
        ):
            row = self.connection.raw_by_id.get(params[0])
            self._one = row
        elif stripped.startswith("INSERT INTO raw_listings"):
            raw_id, ingest_key = params[0], params[1]
            row = {
                "raw_listing_id": raw_id,
                "ingest_key": ingest_key,
                "source_id": params[2],
                "source_posting_id": params[3],
                "canonical_url": params[4],
                "job_title": params[5],
                "company": params[6],
                "location": params[7],
                "description": params[8],
                "work_mode": params[9],
                "employment_type": params[10],
                "experience_required": params[11],
                "key_skills": params[12],
                "salary": params[13],
                "provider_metadata": params[14],
                "content_hash": params[15],
                "retrieved_at": params[16],
                "first_seen_at": params[17],
                "last_seen_at": params[18],
                "identity_status": params[19],
                "linked_opportunity_id": params[20],
            }
            self.connection.raw_by_id[raw_id] = row
            self.connection.raw_by_ingest[ingest_key] = row
            self.rowcount = 1
        elif stripped.startswith("INSERT INTO opportunities"):
            opportunity_id = params[0]
            row = {
                "opportunity_id": opportunity_id,
                "canonical_url": params[1],
                "job_title": params[2],
                "company": params[3],
                "location": params[4],
                "description": params[5],
                "work_mode": params[6],
                "employment_type": params[7],
                "experience_required": params[8],
                "key_skills": params[9],
                "salary": params[10],
                "identity_method": params[11],
                "identity_status": params[12],
                "ambiguity_flag": params[13],
                "first_seen_at": params[14],
                "last_seen_at": params[15],
                "legacy_metadata": params[16],
                "aliases": [],
            }
            self.connection.opportunities[opportunity_id] = row
            self.rowcount = 1
        elif stripped.startswith("SELECT 1 FROM opportunity_aliases WHERE"):
            self._one = (
                {"ok": 1}
                if self.connection.has_alias(
                    params[0], params[1], params[2]
                )
                else None
            )
        elif stripped.startswith("INSERT INTO opportunity_aliases"):
            self.connection.aliases.append(
                {
                    "alias_id": len(self.connection.aliases) + 1,
                    "opportunity_id": params[0],
                    "alias_type": params[1],
                    "alias_value": params[2],
                    "is_current": params[3],
                }
            )
            self.rowcount = 1
        elif stripped.startswith("SELECT alias_id, opportunity_id, alias_type, alias_value, is_current"):
            self._all = [
                alias
                for alias in self.connection.aliases
                if alias["opportunity_id"] == params[0]
            ]
        elif stripped.startswith("SELECT opportunity_id, canonical_url, job_title, company, location,"):
            if "WHERE opportunity_id = %s" in stripped:
                self._one = self.connection.opportunities.get(params[0])
            else:
                self._all = list(self.connection.opportunities.values())
        elif stripped.startswith("INSERT INTO opportunity_sources"):
            self.connection.sources.append(
                {
                    "raw_listing_id": params[0],
                    "opportunity_id": params[1],
                    "source_id": params[2],
                    "source_job_id": params[3],
                    "source_url": params[4],
                    "is_primary": params[5],
                    "link_status": params[6],
                    "link_evidence": params[7],
                }
            )
            self.rowcount = 1
        elif stripped.startswith("INSERT INTO run_stages"):
            self.rowcount = 1
        elif stripped.startswith("INSERT INTO runs"):
            run_id = params[0]
            self.connection.runs[run_id] = {
                "status": params[3],
                "checkpoint": json.loads(params[5]),
            }
            self.rowcount = 1
        elif stripped.startswith("SELECT status, checkpoint FROM runs"):
            self._one = self.connection.runs.get(params[0])
        elif stripped.startswith("INSERT INTO identity_reviews"):
            self.connection.reviews.append(
                {
                    "review_id": params[0],
                    "raw_listing_id": params[1],
                    "candidate_opportunity_id": params[2],
                    "reason": params[3],
                    "status": params[4],
                    "evidence": params[5],
                    "resolution_evidence": params[6],
                    "created_at": params[7],
                    "resolved_at": None,
                }
            )
            self.rowcount = 1
        elif stripped.startswith("SELECT review_id, status FROM identity_reviews"):
            matches = [
                review
                for review in self.connection.reviews
                if review["raw_listing_id"] == params[0]
            ]
            matches.sort(
                key=lambda review: (
                    str(review.get("created_at") or ""),
                    str(review.get("review_id") or ""),
                ),
                reverse=True,
            )
            self._one = matches[0] if matches else None
        elif stripped.startswith(
            "SELECT review_id, raw_listing_id, status, evidence,"
        ):
            self._one = next(
                (
                    review
                    for review in self.connection.reviews
                    if review["review_id"] == params[0]
                ),
                None,
            )
        elif stripped.startswith("UPDATE identity_reviews SET status = 'resolved'"):
            review = next(
                (
                    review
                    for review in self.connection.reviews
                    if review["review_id"] == params[-1]
                ),
                None,
            )
            if review is None or review.get("status") != "open":
                self.rowcount = 0
                return
            review["status"] = "resolved"
            review["resolution_evidence"] = params[0]
            review["resolved_at"] = "2026-12-11T00:00:00Z"
            self.rowcount = 1
        elif stripped.startswith("SELECT raw_listing_id, identity_status FROM raw_listings"):
            self._all = list(self.connection.raw_by_id.values())
        elif stripped.startswith("SELECT raw_listing_id, status FROM identity_reviews"):
            self._all = list(self.connection.reviews)
        elif stripped.startswith("SELECT"):
            if "COUNT(*)" in stripped and "raw_listings" in stripped:
                self._one = {
                    "raw_listings": len(self.connection.raw_by_id),
                    "linked": sum(
                        1
                        for row in self.connection.raw_by_id.values()
                        if row.get("identity_status") == "linked"
                    ),
                    "ambiguous": sum(
                        1
                        for row in self.connection.raw_by_id.values()
                        if row.get("identity_status") == "ambiguous"
                    ),
                    "unidentified": sum(
                        1
                        for row in self.connection.raw_by_id.values()
                        if row.get("identity_status") == "unidentified"
                    ),
                    "confirmed_opportunities": len(self.connection.opportunities),
                    "open_identity_reviews": len(
                        [
                            review
                            for review in self.connection.reviews
                            if review.get("status") == "open"
                        ]
                    ),
                    "closed_identity_reviews": len(
                        [
                            review
                            for review in self.connection.reviews
                            if review.get("status") in {"resolved", "rejected"}
                        ]
                    ),
                    "material_unresolved_identity": bool(
                        any(
                        row.get("identity_status") in {"ambiguous", "unidentified"}
                        and (
                            not any(
                                review.get("raw_listing_id") == row["raw_listing_id"]
                                for review in self.connection.reviews
                            )
                            or any(
                                review.get("raw_listing_id") == row["raw_listing_id"]
                                and review.get("status") == "open"
                                for review in self.connection.reviews
                            )
                        )
                        for row in self.connection.raw_by_id.values()
                    )
                    ),
                }
            else:
                self._one = None
        else:
            raise AssertionError(f"unhandled SQL: {stripped[:120]}")

    def fetchone(self) -> Any:
        return self._one

    def fetchall(self) -> list[dict[str, Any]]:
        return self._all

    def close(self) -> None:
        return None


class FakeConnection:
    def __init__(self) -> None:
        self.raw_by_id: dict[str, dict[str, Any]] = {}
        self.raw_by_ingest: dict[str, dict[str, Any]] = {}
        self.opportunities: dict[str, dict[str, Any]] = {}
        self.aliases: list[dict[str, Any]] = []
        self.sources: list[dict[str, Any]] = []
        self.reviews: list[dict[str, Any]] = []
        self.runs: dict[str, dict[str, Any]] = {}

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def has_alias(
        self,
        opportunity_id: str,
        alias_type: str,
        alias_value: str,
    ) -> bool:
        return any(
            alias["opportunity_id"] == opportunity_id
            and alias["alias_type"] == alias_type
            and alias["alias_value"] == alias_value
            and alias["is_current"]
            for alias in self.aliases
        )


def _raw(**overrides: Any) -> dict[str, Any]:
    raw = {
        "raw_listing_id": "raw_1",
        "ingest_key": "ingest_1",
        "source_id": "jooble",
        "source_posting_id": "123",
        "canonical_url": "https://example.com/jobs/1",
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "Python role",
        "work_mode": "Remote",
        "employment_type": "Full-time",
        "experience_required": "3+ years",
        "key_skills": ["Python"],
        "salary": "100k",
        "provider_metadata": {"source": "fake"},
        "content_hash": "hash_1",
        "retrieved_at": "2026-12-10T00:00:00Z",
        "identity_status": "unidentified",
        "linked_opportunity_id": None,
    }
    raw.update(overrides)
    return raw


def _opportunity(opportunity_id: str = "opp_1", **overrides: Any) -> dict[str, Any]:
    opportunity = {
        "opportunity_id": opportunity_id,
        "canonical_url": "https://example.com/jobs/1",
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "Python role",
        "work_mode": "Remote",
        "employment_type": "Full-time",
        "experience_required": "3+ years",
        "key_skills": ["Python"],
        "salary": "100k",
        "identity_method": "conservative_combined_key",
        "identity_status": "confirmed",
        "ambiguity_flag": False,
        "first_seen_at": "2026-12-10T00:00:00Z",
        "last_seen_at": "2026-12-10T00:00:00Z",
        "legacy_metadata": {},
    }
    opportunity.update(overrides)
    return opportunity


def test_postgres_repository_requires_connection() -> None:
    with pytest.raises(RepositoryError):
        PostgresOpportunityRepository().upsert_raw_listing(_raw())


def test_postgres_run_checkpoint_round_trip_offline() -> None:
    connection = FakeConnection()
    repository = PostgresRunCheckpointRepository(connection)
    payload = checkpoint_payload(
        run_id="run-pg",
        status="Partial",
        stages={"final": "pending"},
        evaluations=[],
        decisions=[],
        tracker_rows=[["row"]],
        opportunity_states={"opp_1": {"decision": "RETAIN", "preliminary": True}},
    )
    repository.put("run-pg", payload, candidate_id="candidate", policy_id="policy")

    stored = repository.get("run-pg")
    assert stored is not None
    assert stored["status"] == "Partial"
    assert stored["tracker_rows"] == [["row"]]
    assert stored["opportunity_states"]["opp_1"]["preliminary"] is True

    completed = dict(payload)
    completed["status"] = "Completed"
    completed["result"] = {"run_id": "run-pg", "status": "Completed"}
    repository.put("run-pg", completed, candidate_id="candidate", policy_id="policy")
    assert repository.get("run-pg")["status"] == "Completed"


def test_postgres_repository_upsert_raw_and_opportunity() -> None:
    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)

    raw = repository.upsert_raw_listing(_raw())
    assert raw["raw_listing_id"] == "raw_1"
    assert raw["ingest_key"] == "ingest_1"

    opportunity = repository.upsert_opportunity(_opportunity())
    assert opportunity["opportunity_id"] == "opp_1"
    assert opportunity["canonical_url"] == "https://example.com/jobs/1"
    assert any(
        alias["alias_type"] == "canonical_url"
        and alias["alias_value"] == "https://example.com/jobs/1"
        for alias in opportunity["aliases"]
    )


def test_postgres_upsert_raw_listing_returns_full_normalized_row() -> None:
    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)

    raw = repository.upsert_raw_listing(_raw())

    assert raw["raw_listing_id"] == "raw_1"
    assert raw["ingest_key"] == "ingest_1"
    assert raw["job_title"] == "Engineer"
    assert raw["company"] == "Acme"
    assert raw["description"] == "Python role"
    assert raw["content_hash"] == "hash_1"
    assert raw["source_posting_id"] == "123"
    assert raw["canonical_url"] == "https://example.com/jobs/1"


def test_postgres_repository_resolves_linked_raw_listing() -> None:
    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)

    raw = _raw()
    repository.upsert_raw_listing(raw)
    opportunity = _opportunity()
    repository.upsert_opportunity(opportunity)
    # The raw carries both URL and posting ID; expose the posting-ID alias so
    # the conservative identity rule sees both strong identifiers agree.
    repository.add_alias(
        opportunity["opportunity_id"],
        "source_posting_id",
        raw["source_posting_id"],
    )

    decision = repository.resolve_raw_listing("raw_1")
    assert decision.status == "linked"
    assert decision.opportunity_id == "opp_1"
    assert connection.raw_by_id["raw_1"]["identity_status"] == "linked"
    assert connection.raw_by_id["raw_1"]["linked_opportunity_id"] == "opp_1"
    assert connection.sources[-1]["is_primary"] is True


def test_postgres_repository_marks_ambiguous_identity() -> None:
    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)

    repository.upsert_raw_listing(
        _raw(canonical_url="https://example.com/jobs/3")
    )
    repository.upsert_opportunity(
        _opportunity("opp_1", canonical_url="https://example.com/jobs/1")
    )
    repository.upsert_opportunity(
        _opportunity(
            "opp_2",
            canonical_url="https://example.com/jobs/2",
        )
    )

    decision = repository.resolve_raw_listing("raw_1")
    assert decision.status == "ambiguous"
    assert set(decision.candidates or []) == {"opp_1", "opp_2"}
    assert connection.raw_by_id["raw_1"]["identity_status"] == "ambiguous"
    assert connection.raw_by_id["raw_1"]["linked_opportunity_id"] is None
    assert connection.reviews


def test_postgres_repository_marks_unidentified_identity() -> None:
    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)

    repository.upsert_raw_listing(_raw())
    decision = repository.resolve_raw_listing("raw_1")
    assert decision.status == "unidentified"
    assert connection.raw_by_id["raw_1"]["identity_status"] == "unidentified"
    assert connection.raw_by_id["raw_1"]["linked_opportunity_id"] is None


def test_postgres_identity_closure_and_material_check() -> None:
    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)

    repository.upsert_raw_listing(_raw(canonical_url="https://example.com/jobs/3"))
    repository.upsert_opportunity(
        _opportunity("opp_1", canonical_url="https://example.com/jobs/1")
    )
    repository.upsert_opportunity(
        _opportunity("opp_2", canonical_url="https://example.com/jobs/2")
    )

    decision = repository.resolve_raw_listing("raw_1")
    assert decision.status == "ambiguous"
    counts = repository.coverage_counts()
    assert counts["open_identity_reviews"] == 1
    assert counts["closed_identity_reviews"] == 0
    assert counts["material_unresolved_identity"] is True

    closed = repository.close_identity_review(
        decision.review_id,
        "confirmed_irrelevant",
        evidence={"basis": "fake connection test"},
    )
    assert closed["status"] == "resolved"
    counts = repository.coverage_counts()
    assert counts["open_identity_reviews"] == 0
    assert counts["closed_identity_reviews"] == 1
    assert counts["material_unresolved_identity"] is False

    # Re-resolution must reuse the closed review rather than reopen it or
    # insert a duplicate open review.
    again = repository.resolve_raw_listing("raw_1")
    assert again.status == "ambiguous"
    assert again.review_id == decision.review_id
    counts = repository.coverage_counts()
    assert counts["open_identity_reviews"] == 0
    assert counts["closed_identity_reviews"] == 1


def test_postgres_rejects_invalid_or_repeat_identity_closure() -> None:
    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)

    repository.upsert_raw_listing(_raw(canonical_url="https://example.com/jobs/3"))
    repository.upsert_opportunity(
        _opportunity("opp_1", canonical_url="https://example.com/jobs/1")
    )
    repository.upsert_opportunity(
        _opportunity("opp_2", canonical_url="https://example.com/jobs/2")
    )
    decision = repository.resolve_raw_listing("raw_1")
    assert decision.status == "ambiguous"

    try:
        repository.close_identity_review(decision.review_id, "maybe_duplicate")
    except RepositoryError as exc:
        assert "invalid closure reason" in str(exc)
    else:
        raise AssertionError("invalid closure reason was accepted")

    repository.close_identity_review(decision.review_id, "withdrawn")
    try:
        repository.close_identity_review(decision.review_id, "confirmed_duplicate")
    except RepositoryError as exc:
        assert "not open" in str(exc)
    else:
        raise AssertionError("repeat closure was accepted")


def test_postgres_repository_coverage_counts() -> None:
    connection = FakeConnection()
    repository = PostgresOpportunityRepository(connection)

    raw = _raw()
    repository.upsert_raw_listing(raw)
    opportunity = _opportunity()
    repository.upsert_opportunity(opportunity)
    # The raw carries both URL and posting ID; expose the posting-ID alias so
    # the conservative identity rule sees both strong identifiers agree.
    repository.add_alias(
        opportunity["opportunity_id"],
        "source_posting_id",
        raw["source_posting_id"],
    )
    repository.resolve_raw_listing("raw_1")

    counts = repository.coverage_counts()
    assert counts == {
        "raw_listings": 1,
        "linked": 1,
        "ambiguous": 0,
        "unidentified": 0,
        "confirmed_opportunities": 1,
        "open_identity_reviews": 0,
        "closed_identity_reviews": 0,
        "material_unresolved_identity": False,
    }
