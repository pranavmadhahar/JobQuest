"""PostgreSQL regression tests for identity resolution without URLs.

The no-URL path exercises both the unidentified/ambiguous branches and the
identity-review insert. Each test runs in a transaction that is rolled back, so
the disposable database is not modified or cleaned up by the test.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg
import pytest

DSN = os.environ.get("JOBQUEST_IT_BROKER_DATABASE_URL") or os.environ.get(
    "JOBQUEST_IT_DATABASE_URL"
)
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set JOBQUEST_IT_BROKER_DATABASE_URL or JOBQUEST_IT_DATABASE_URL",
)


def _now() -> datetime:
    return datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def _raw(
    ingest_key: str,
    raw_listing_id: str,
    *,
    url: str | None,
    title: str,
    company: str,
    location: str,
    description: str,
) -> dict[str, Any]:
    return {
        "ingest_key": ingest_key,
        "raw_listing_id": raw_listing_id,
        "source_id": "jooble",
        "source_posting_id": "",
        "canonical_url": url or "",
        "job_url": url or "",
        "job_title": title,
        "company": company,
        "location": location,
        "description": description,
        "content_hash": hashlib.sha256(
            f"{title}\x00{company}\x00{location}\x00{description}".encode()
        ).hexdigest(),
        "employment_type": "Full-time",
        "retrieved_at": _now(),
        "first_seen_at": _now(),
        "last_seen_at": _now(),
        "posted_at": _now(),
    }


def _seed_opportunity(
    repo: Any,
    opportunity_id: str,
    url: str,
    *,
    title: str,
    company: str,
    location: str,
    description: str,
) -> None:
    repo.upsert_opportunity(
        {
            "opportunity_id": opportunity_id,
            "canonical_url": url,
            "job_title": title,
            "company": company,
            "location": location,
            "description": description,
            "employment_type": "Full-time",
            "identity_status": "confirmed",
            "first_seen_at": _now(),
            "last_seen_at": _now(),
        }
    )


def _review_count(conn: psycopg.Connection, raw_listing_id: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM identity_reviews WHERE raw_listing_id = %s",
            (raw_listing_id,),
        )
        return int(cur.fetchone()[0])


@pytest.fixture
def conn():
    assert DSN is not None
    connection = psycopg.connect(DSN)
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


def test_url_present_links_and_repeats_consistently(conn):
    from scripts.opportunity_repository import PostgresOpportunityRepository

    repo = PostgresOpportunityRepository(conn)
    url = "https://example.com/jobs/url-present"
    _seed_opportunity(
        repo,
        "opp_url_present",
        url,
        title="Backend Engineer",
        company="Acme",
        location="Remote",
        description="Python FastAPI PostgreSQL",
    )

    raw = _raw(
        "posting:jooble:url-present",
        "raw-url-present-1",
        url=url,
        title="Backend Engineer",
        company="Acme",
        location="Remote",
        description="Python FastAPI PostgreSQL",
    )
    repo.upsert_raw_listing(raw)
    decision = repo.resolve_raw_listing("raw-url-present-1")
    assert decision.status == "linked", decision
    assert decision.opportunity_id == "opp_url_present", decision
    assert _review_count(conn, "raw-url-present-1") == 0

    # A repeated ingest for the same listing must preserve the linked identity
    # and must not create a duplicate review or move the raw to another ID.
    repeated = dict(raw)
    repeated["last_seen_at"] = _now() + timedelta(hours=1)
    repo.upsert_raw_listing(repeated)
    repeated_decision = repo.resolve_raw_listing("raw-url-present-1")
    assert repeated_decision.status == "linked", repeated_decision
    assert repeated_decision.opportunity_id == "opp_url_present"
    assert _review_count(conn, "raw-url-present-1") == 0
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM raw_listings WHERE ingest_key = %s",
            ("posting:jooble:url-present",),
        )
        assert cur.fetchone()[0] == 1


def test_url_absent_ambiguous_review_and_repeats_consistently(conn):
    from scripts.opportunity_repository import PostgresOpportunityRepository

    repo = PostgresOpportunityRepository(conn)
    title = "Data Platform Engineer"
    company = "Globex"
    location = "Remote"
    description = "Python Spark Kafka data platform"
    _seed_opportunity(
        repo,
        "opp_no_url_a",
        "https://example.com/jobs/no-url-a",
        title=title,
        company=company,
        location=location,
        description=description,
    )
    _seed_opportunity(
        repo,
        "opp_no_url_b",
        "https://example.com/jobs/no-url-b",
        title=title,
        company=company,
        location=location,
        description=description,
    )

    raw = _raw(
        "posting:jooble:no-url-ambiguous",
        "raw-no-url-1",
        url=None,
        title=title,
        company=company,
        location=location,
        description=description,
    )
    repo.upsert_raw_listing(raw)
    decision = repo.resolve_raw_listing("raw-no-url-1")
    assert decision.status == "ambiguous", decision
    assert set(decision.candidates) == {"opp_no_url_a", "opp_no_url_b"}
    assert _review_count(conn, "raw-no-url-1") == 1

    # Repeating the same ingest key must reuse the raw and its open review; it
    # must not create a second review or silently choose one candidate.
    repeated = dict(raw)
    repeated["last_seen_at"] = _now() + timedelta(hours=1)
    repo.upsert_raw_listing(repeated)
    repeated_decision = repo.resolve_raw_listing("raw-no-url-1")
    assert repeated_decision.status == "ambiguous", repeated_decision
    assert set(repeated_decision.candidates) == {
        "opp_no_url_a",
        "opp_no_url_b",
    }
    assert _review_count(conn, "raw-no-url-1") == 1

    # A new ingest for the same conservative key is a separate raw listing. It
    # is also ambiguous and gets its own review; the policy never speculatively
    # merges it with the existing opportunity.
    new_listing = dict(raw)
    new_listing["ingest_key"] = "posting:jooble:no-url-ambiguous-2"
    new_listing["raw_listing_id"] = "raw-no-url-2"
    new_listing["last_seen_at"] = _now() + timedelta(hours=2)
    repo.upsert_raw_listing(new_listing)
    new_decision = repo.resolve_raw_listing("raw-no-url-2")
    assert new_decision.status == "ambiguous", new_decision
    assert set(new_decision.candidates) == {"opp_no_url_a", "opp_no_url_b"}
    assert _review_count(conn, "raw-no-url-2") == 1
    assert _review_count(conn, "raw-no-url-1") == 1
