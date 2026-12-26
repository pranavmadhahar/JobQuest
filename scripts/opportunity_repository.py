"""Raw/opportunity persistence and identity resolution.

The in-memory implementation is the offline/test path. The PostgreSQL
implementation uses the schema in ``migrations/0001_init.sql`` and the
connection helpers in :mod:`scripts.jobquest_db`. Both implement the same
small repository surface used by the pipeline.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Protocol, Sequence

from .normalization import (
    closure_reason_valid,
    derive_identity_candidates,
    normalize_raw_listing,
    normalize_text,
    normalize_url,
)


class RepositoryError(RuntimeError):
    """Raised when persistence cannot satisfy the frozen invariants."""


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _max_numeric_suffix(values: Iterable[str], prefix: str) -> int:
    max_suffix = 0
    for value in values:
        match = re.fullmatch(rf"{prefix}(\d+)", value)
        if match:
            max_suffix = max(max_suffix, int(match.group(1)))
    return max_suffix


def _utc_now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


@dataclass
class IdentityDecision:
    raw_listing_id: str
    status: str
    opportunity_id: str = ""
    review_id: str = ""
    candidates: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)


class OpportunityRepository(Protocol):
    def upsert_raw_listing(self, raw: Mapping[str, Any]) -> dict[str, Any]: ...

    def resolve_raw_listing(
        self,
        raw_listing_id: str,
        *,
        opportunities: Sequence[Mapping[str, Any]] | None = None,
    ) -> IdentityDecision: ...

    def upsert_opportunity(
        self,
        opportunity: Mapping[str, Any],
    ) -> dict[str, Any]: ...

    def get_opportunity(self, opportunity_id: str) -> dict[str, Any] | None: ...

    def get_raw_listings(
        self, raw_listing_ids: Sequence[str]
    ) -> list[dict[str, Any]]: ...

    def list_source_provenance(
        self, raw_listing_ids: Sequence[str]
    ) -> list[dict[str, Any]]: ...

    def list_opportunities(self) -> list[dict[str, Any]]: ...

    def add_alias(
        self,
        opportunity_id: str,
        alias_type: str,
        alias_value: str,
        *,
        is_current: bool = True,
    ) -> None: ...

    def add_source(
        self,
        raw_listing_id: str,
        opportunity_id: str | None,
        *,
        source_id: str,
        source_job_id: str = "",
        source_url: str = "",
        is_primary: bool = False,
        link_status: str = "linked",
        link_evidence: dict[str, Any] | None = None,
    ) -> None: ...


class InMemoryOpportunityRepository:
    """Deterministic in-memory repository for offline development/tests."""

    def __init__(self) -> None:
        self.raw_listings: dict[str, dict[str, Any]] = {}
        self.opportunities: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, list[dict[str, Any]]] = {}
        self.opportunity_sources: list[dict[str, Any]] = []
        self.identity_reviews: list[dict[str, Any]] = []
        self._next_review_number = 0
        self._alias_serial = 0

    def _raw(self, raw_listing_id: str) -> dict[str, Any]:
        try:
            return self.raw_listings[raw_listing_id]
        except KeyError as exc:
            raise RepositoryError(
                f"unknown raw listing: {raw_listing_id}"
            ) from exc

    def _opportunity(
        self, opportunity_id: str
    ) -> dict[str, Any]:
        try:
            return self.opportunities[opportunity_id]
        except KeyError as exc:
            raise RepositoryError(
                f"unknown opportunity: {opportunity_id}"
            ) from exc

    def upsert_raw_listing(
        self, raw: Mapping[str, Any]
    ) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise ValueError("raw listing must be an object")

        ingest_key = _text(raw.get("ingest_key"))
        if not ingest_key:
            raise RepositoryError("raw listing requires ingest_key")

        existing = next(
            (
                item
                for item in self.raw_listings.values()
                if _text(item.get("ingest_key")) == ingest_key
            ),
            None,
        )

        record = dict(raw)
        record.setdefault("identity_status", "unidentified")
        record.setdefault("linked_opportunity_id", "")
        record.setdefault("first_seen_at", record.get("retrieved_at") or "")
        record.setdefault("last_seen_at", record.get("retrieved_at") or "")

        if existing is not None:
            # Reuse the existing raw listing and its identity/review state.
            # Retry data may contain only default/unidentified values; those
            # must not overwrite an ambiguous or linked disposition.
            merged = dict(existing)
            incoming_status = _text(record.get("identity_status")) or "unidentified"
            incoming_linked = _text(record.get("linked_opportunity_id"))
            existing_status = _text(existing.get("identity_status"))
            preserve_identity = (
                incoming_status == "unidentified"
                and not incoming_linked
                and existing_status in {"linked", "ambiguous", "unidentified"}
            )
            if preserve_identity:
                merged["identity_status"] = existing_status
                merged["linked_opportunity_id"] = _text(
                    existing.get("linked_opportunity_id")
                )
            else:
                merged["identity_status"] = incoming_status
                merged["linked_opportunity_id"] = (
                    incoming_linked if incoming_status == "linked" else ""
                )

            # The ingest key is the idempotency key, so the existing row is
            # authoritative for its ID and first-seen provenance.
            merged["raw_listing_id"] = (
                _text(existing.get("raw_listing_id")) or new_id("raw")
            )
            if _text(existing.get("first_seen_at")):
                merged["first_seen_at"] = existing["first_seen_at"]

            # Update observed metadata/content, excluding identity and the
            # original first-seen/last-seen provenance.
            for key, value in record.items():
                if key in {
                    "raw_listing_id",
                    "identity_status",
                    "linked_opportunity_id",
                    "first_seen_at",
                    "last_seen_at",
                }:
                    continue
                merged[key] = value
            if _text(record.get("last_seen_at")):
                merged["last_seen_at"] = record["last_seen_at"]
            elif _text(record.get("retrieved_at")):
                merged["last_seen_at"] = record["retrieved_at"]

            self.raw_listings[merged["raw_listing_id"]] = merged
            return merged

        if not _text(record.get("raw_listing_id")):
            record["raw_listing_id"] = new_id("raw")
        self.raw_listings[record["raw_listing_id"]] = record
        return record

    def add_alias(
        self,
        opportunity_id: str,
        alias_type: str,
        alias_value: str,
        *,
        is_current: bool = True,
    ) -> None:
        opportunity = self._opportunity(opportunity_id)
        alias_type = normalize_text(alias_type)
        alias_value = normalize_url(alias_value) if alias_type == "canonical_url" else normalize_text(alias_value)
        if not alias_type or not alias_value:
            raise RepositoryError("alias type and value are required")

        aliases = self.aliases.setdefault(opportunity_id, [])
        for alias in aliases:
            if (
                alias.get("alias_type") == alias_type
                and alias.get("alias_value") == alias_value
                and alias.get("is_current")
            ):
                return

        aliases.append(
            {
                "alias_id": f"alias_{self._next_alias_number()}",
                "opportunity_id": opportunity_id,
                "alias_type": alias_type,
                "alias_value": alias_value,
                "is_current": bool(is_current),
            }
        )
        opportunity["canonical_url"] = (
            alias_value
            if alias_type == "canonical_url" and is_current
            else opportunity.get("canonical_url", "")
        )

    def _next_alias_number(self) -> int:
        self._alias_serial += 1
        return self._alias_serial

    _alias_serial: int = 0

    def add_source(
        self,
        raw_listing_id: str,
        opportunity_id: str | None,
        *,
        source_id: str,
        source_job_id: str = "",
        source_url: str = "",
        is_primary: bool = False,
        link_status: str = "linked",
        link_evidence: Mapping[str, Any] | None = None,
    ) -> None:
        raw = self._raw(raw_listing_id)
        self.opportunity_sources.append(
            {
                "source_id": source_id,
                "source_job_id": source_job_id,
                "source_url": source_url,
                "raw_listing_id": raw_listing_id,
                "opportunity_id": opportunity_id or "",
                "is_primary": bool(is_primary),
                "link_status": link_status,
                "link_evidence": dict(link_evidence or {}),
            }
        )

    def upsert_opportunity(
        self,
        opportunity: Mapping[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(opportunity, Mapping):
            raise ValueError("opportunity must be an object")

        record = dict(opportunity)
        opportunity_id = _text(record.get("opportunity_id"))
        if not opportunity_id:
            opportunity_id = new_id("opp")
            record["opportunity_id"] = opportunity_id

        canonical_url = normalize_url(
            record.get("canonical_url") or record.get("job_url") or ""
        )
        if canonical_url:
            record["canonical_url"] = canonical_url

        self.opportunities[opportunity_id] = record
        self.aliases.setdefault(opportunity_id, [])
        if canonical_url and not any(
            alias.get("alias_type") == "canonical_url"
            and alias.get("alias_value") == canonical_url
            for alias in self.aliases[opportunity_id]
        ):
            self.add_alias(
                opportunity_id,
                "canonical_url",
                canonical_url,
                is_current=True,
            )

        for source in record.get("sources", []) or []:
            if isinstance(source, Mapping):
                self.add_source(
                    _text(source.get("raw_listing_id")),
                    opportunity_id,
                    source_id=_text(source.get("source_id")),
                    source_job_id=_text(source.get("source_job_id")),
                    source_url=normalize_url(source.get("source_url")),
                    is_primary=bool(source.get("is_primary", False)),
                    link_status=_text(source.get("link_status")) or "linked",
                    link_evidence=source.get("link_evidence"),
                )

        return record

    def get_opportunity(
        self, opportunity_id: str
    ) -> dict[str, Any] | None:
        opportunity = self.opportunities.get(opportunity_id)
        if opportunity is None:
            return None
        return {
            **opportunity,
            "aliases": list(self.aliases.get(opportunity_id, [])),
        }

    def get_raw_listings(
        self, raw_listing_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for raw_id in dict.fromkeys(str(item) for item in raw_listing_ids):
            result.append(dict(self._raw(raw_id)))
        return result

    def list_source_provenance(
        self, raw_listing_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        selected = set(str(item) for item in raw_listing_ids)
        return [
            dict(item)
            for item in self.opportunity_sources
            if str(item.get("raw_listing_id") or "") in selected
        ]

    def list_opportunities(self) -> list[dict[str, Any]]:
        return [
            {
                **opportunity,
                "aliases": list(self.aliases.get(opportunity_id, [])),
            }
            for opportunity_id, opportunity in self.opportunities.items()
        ]

    def resolve_raw_listing(
        self,
        raw_listing_id: str,
        *,
        opportunities: Sequence[Mapping[str, Any]] | None = None,
    ) -> IdentityDecision:
        raw = self._raw(raw_listing_id)
        pool = (
            list(opportunities)
            if opportunities is not None
            else self.list_opportunities()
        )

        status, candidates = derive_identity_candidates(raw, pool)

        if status == "linked" and len(candidates) == 1:
            opportunity_id = candidates[0]
            self._opportunity(opportunity_id)
            raw["identity_status"] = "linked"
            raw["linked_opportunity_id"] = opportunity_id
            self.add_source(
                raw_listing_id,
                opportunity_id,
                source_id=_text(raw.get("source_id")),
                source_job_id=_text(raw.get("source_posting_id")),
                source_url=_text(raw.get("canonical_url")),
                is_primary=True,
                link_status="linked",
                link_evidence={"method": "source_posting_id_or_url"},
            )
            return IdentityDecision(
                raw_listing_id=raw_listing_id,
                status="linked",
                opportunity_id=opportunity_id,
                candidates=[opportunity_id],
            )

        if status == "ambiguous":
            raw["identity_status"] = "ambiguous"
            raw["linked_opportunity_id"] = ""
            existing = [
                review
                for review in self.identity_reviews
                if _text(review.get("raw_listing_id")) == raw_listing_id
            ]
            open_review = next(
                (
                    review
                    for review in existing
                    if _text(review.get("status")) == "open"
                ),
                None,
            )
            if open_review is not None:
                return IdentityDecision(
                    raw_listing_id=raw_listing_id,
                    status="ambiguous",
                    candidates=candidates,
                    review_id=_text(open_review.get("review_id")),
                )
            closed_review = next(
                (review for review in reversed(existing) if review),
                None,
            )
            if closed_review is not None:
                return IdentityDecision(
                    raw_listing_id=raw_listing_id,
                    status="ambiguous",
                    candidates=candidates,
                    review_id=_text(closed_review.get("review_id")),
                )
            review = {
                "review_id": self._next_review_id(),
                "raw_listing_id": raw_listing_id,
                "candidate_opportunity_ids": candidates,
                "reason": "ambiguous_match",
                "status": "open",
                "evidence": {
                    "canonical_url": raw.get("canonical_url", ""),
                    "source_posting_id": raw.get("source_posting_id", ""),
                },
                "created_at": raw.get("first_seen_at") or "",
                "resolved_at": "",
            }
            self.identity_reviews.append(review)
            self.add_source(
                raw_listing_id,
                None,
                source_id=_text(raw.get("source_id")),
                source_job_id=_text(raw.get("source_posting_id")),
                source_url=_text(raw.get("canonical_url")),
                link_status="ambiguous",
                link_evidence={"candidate_ids": candidates},
            )
            return IdentityDecision(
                raw_listing_id=raw_listing_id,
                status="ambiguous",
                candidates=candidates,
                review_id=review["review_id"],
            )

        raw["identity_status"] = "unidentified"
        raw["linked_opportunity_id"] = ""
        self.add_source(
            raw_listing_id,
            None,
            source_id=_text(raw.get("source_id")),
            source_job_id=_text(raw.get("source_posting_id")),
            source_url=_text(raw.get("canonical_url")),
            link_status="unidentified",
            link_evidence={"reason": "insufficient_evidence"},
        )
        return IdentityDecision(
            raw_listing_id=raw_listing_id,
            status="unidentified",
        )

    def _next_review_id(self) -> str:
        self._next_review_number += 1
        return f"rev_{self._next_review_number}"

    def has_material_unresolved_identity(self) -> bool:
        """True when an open ambiguous/unidentified review exists.

        A raw listing with only closed reviews is not material. A raw listing
        with no review at all is treated as material because its disposition
        lacks an explicit resolution.
        """

        for raw in self.raw_listings.values():
            if _text(raw.get("identity_status")) not in {"ambiguous", "unidentified"}:
                continue
            raw_id = _text(raw.get("raw_listing_id"))
            reviews = [
                review
                for review in self.identity_reviews
                if _text(review.get("raw_listing_id")) == raw_id
            ]
            if not reviews or any(
                _text(review.get("status")) == "open" for review in reviews
            ):
                return True
        return False

    def close_identity_review(
        self,
        review_id: str,
        closure_reason: str,
        *,
        evidence: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Close an open review with a valid documented closure reason."""

        if not closure_reason_valid(closure_reason):
            raise RepositoryError(f"invalid closure reason: {closure_reason!r}")
        for review in self.identity_reviews:
            if _text(review.get("review_id")) != review_id:
                continue
            if _text(review.get("status")) != "open":
                raise RepositoryError(f"identity review is not open: {review_id}")
            review["status"] = "resolved"
            review["resolution_reason"] = closure_reason
            review["resolution_evidence"] = dict(
                evidence or {"closure_reason": closure_reason}
            )
            review["resolved_at"] = _utc_now_iso()
            return review
        raise RepositoryError(f"unknown identity review: {review_id}")

    def coverage_counts(self) -> dict[str, int | bool]:
        statuses = [
            _text(raw.get("identity_status")) or "unidentified"
            for raw in self.raw_listings.values()
        ]
        open_reviews = sum(
            1
            for review in self.identity_reviews
            if _text(review.get("status")) == "open"
        )
        return {
            "raw_listings": len(self.raw_listings),
            "linked": statuses.count("linked"),
            "ambiguous": statuses.count("ambiguous"),
            "unidentified": statuses.count("unidentified"),
            "confirmed_opportunities": len(self.opportunities),
            "open_identity_reviews": open_reviews,
            "closed_identity_reviews": sum(
                1
                for review in self.identity_reviews
                if _text(review.get("status")) in {"resolved", "rejected"}
            ),
            "material_unresolved_identity": self.has_material_unresolved_identity(),
        }


class JsonOpportunityRepository:
    """Durable JSON wrapper around the in-memory opportunity repository.

    The wrapper persists raw listings, opportunities, aliases, sources and
    identity reviews after every mutation so process restarts can resume
    identity work without rebuilding or duplicating opportunities.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._repository = InMemoryOpportunityRepository()
        self._save_depth = 0
        if self.path.exists():
            self._load()

    @contextmanager
    def deferred_save(self):
        """Batch JSON mutations into one atomic replacement."""

        self._save_depth += 1
        try:
            yield
        finally:
            self._save_depth -= 1
            if self._save_depth == 0:
                self._save()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RepositoryError(
                f"unable to read opportunity repository {self.path}: {exc}"
            ) from exc
        if not isinstance(data, dict):
            raise RepositoryError(
                f"opportunity repository {self.path} must contain a JSON object"
            )
        self._repository.raw_listings = dict(data.get("raw_listings") or {})
        self._repository.opportunities = dict(data.get("opportunities") or {})
        self._repository.aliases = {
            str(key): list(value)
            for key, value in (data.get("aliases") or {}).items()
        }
        self._repository.opportunity_sources = list(
            data.get("opportunity_sources") or []
        )
        self._repository.identity_reviews = list(
            data.get("identity_reviews") or []
        )
        self._repository._next_review_number = _max_numeric_suffix(
            (
                _text(review.get("review_id"))
                for review in self._repository.identity_reviews
            ),
            "rev_",
        )
        self._repository._alias_serial = _max_numeric_suffix(
            (
                _text(alias.get("alias_id"))
                for aliases in self._repository.aliases.values()
                for alias in aliases
            ),
            "alias_",
        )

    def _save(self) -> None:
        if self._save_depth:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "raw_listings": self._repository.raw_listings,
            "opportunities": self._repository.opportunities,
            "aliases": self._repository.aliases,
            "opportunity_sources": self._repository.opportunity_sources,
            "identity_reviews": self._repository.identity_reviews,
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, default=str),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def upsert_raw_listing(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        result = self._repository.upsert_raw_listing(raw)
        self._save()
        return result

    def upsert_opportunity(
        self, opportunity: Mapping[str, Any]
    ) -> dict[str, Any]:
        result = self._repository.upsert_opportunity(opportunity)
        self._save()
        return result

    def add_alias(
        self,
        opportunity_id: str,
        alias_type: str,
        alias_value: str,
        *,
        is_current: bool = True,
    ) -> None:
        self._repository.add_alias(
            opportunity_id, alias_type, alias_value, is_current=is_current
        )
        self._save()

    def add_source(
        self,
        raw_listing_id: str,
        opportunity_id: str | None,
        *,
        source_id: str,
        source_job_id: str = "",
        source_url: str = "",
        is_primary: bool = False,
        link_status: str = "linked",
        link_evidence: dict[str, Any] | None = None,
    ) -> None:
        self._repository.add_source(
            raw_listing_id,
            opportunity_id,
            source_id=source_id,
            source_job_id=source_job_id,
            source_url=source_url,
            is_primary=is_primary,
            link_status=link_status,
            link_evidence=link_evidence,
        )
        self._save()

    def resolve_raw_listing(
        self,
        raw_listing_id: str,
        *,
        opportunities: Sequence[Mapping[str, Any]] | None = None,
    ) -> IdentityDecision:
        result = self._repository.resolve_raw_listing(
            raw_listing_id, opportunities=opportunities
        )
        self._save()
        return result

    def get_opportunity(self, opportunity_id: str) -> dict[str, Any] | None:
        return self._repository.get_opportunity(opportunity_id)

    def get_raw_listings(
        self, raw_listing_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        return self._repository.get_raw_listings(raw_listing_ids)

    def list_source_provenance(
        self, raw_listing_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        return self._repository.list_source_provenance(raw_listing_ids)

    def list_opportunities(self) -> list[dict[str, Any]]:
        return self._repository.list_opportunities()

    def has_material_unresolved_identity(self) -> bool:
        return self._repository.has_material_unresolved_identity()

    def close_identity_review(
        self,
        review_id: str,
        closure_reason: str,
        *,
        evidence: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        result = self._repository.close_identity_review(
            review_id, closure_reason, evidence=evidence
        )
        self._save()
        return result

    def coverage_counts(self) -> dict[str, int | bool]:
        return self._repository.coverage_counts()


class PostgresOpportunityRepository:
    """PostgreSQL repository backed by ``migrations/0001_init.sql``.

    The class is intentionally database-engine specific: it never silently
    falls back to SQLite or the in-memory implementation. Callers must supply
    an open connection from :mod:`scripts.jobquest_db` and run the approved
    migrations first. All methods are idempotent with respect to the natural
    keys used by the pipeline.
    """

    def __init__(self, connection: Any | None = None) -> None:
        self.connection = connection

    def _require_connection(self) -> Any:
        if self.connection is None:
            raise RepositoryError(
                "PostgreSQL repository requires an open database connection; "
                "offline tests must use InMemoryOpportunityRepository"
            )
        return self.connection

    def _row_dict(
        self,
        cursor: Any,
        row: Any,
    ) -> dict[str, Any] | None:
        if row is None:
            return None
        if hasattr(row, "keys"):
            return dict(row)
        description = getattr(cursor, "description", None) or []
        names = [getattr(item, "name", item[0]) for item in description]
        return dict(zip(names, row))

    def _fetch_one(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> dict[str, Any] | None:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            return self._row_dict(cursor, cursor.fetchone())
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def _fetch_all(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> list[dict[str, Any]]:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            rows = cursor.fetchall() or []
            converted: list[dict[str, Any]] = []
            for row in rows:
                if hasattr(row, "keys"):
                    converted.append(dict(row))
                else:
                    item = self._row_dict(cursor, row)
                    if item is not None:
                        converted.append(item)
            return converted
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def _execute(
        self,
        sql: str,
        params: Sequence[Any] = (),
    ) -> int:
        connection = self._require_connection()
        cursor = connection.cursor()
        try:
            cursor.execute(sql, params)
            return int(getattr(cursor, "rowcount", 0) or 0)
        finally:
            close = getattr(cursor, "close", None)
            if callable(close):
                close()

    def _json(self, value: Mapping[str, Any] | None) -> str:
        import json

        return json.dumps(dict(value or {}), sort_keys=True, default=str)

    def upsert_raw_listing(
        self,
        raw: Mapping[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise ValueError("raw listing must be an object")

        ingest_key = str(raw.get("ingest_key") or "").strip()
        if not ingest_key:
            raise RepositoryError("raw listing requires ingest_key")

        existing = self._fetch_one(
            """
            SELECT raw_listing_id
            FROM raw_listings
            WHERE ingest_key = %s
            """,
            (ingest_key,),
        )
        if existing is not None:
            self._execute(
                """
                UPDATE raw_listings SET
                    source_id = COALESCE(%s, source_id),
                    source_posting_id = COALESCE(%s, source_posting_id),
                    canonical_url = COALESCE(NULLIF(%s, ''), canonical_url),
                    job_title = COALESCE(NULLIF(%s, ''), job_title),
                    company = COALESCE(NULLIF(%s, ''), company),
                    location = COALESCE(NULLIF(%s, ''), location),
                    description = COALESCE(NULLIF(%s, ''), description),
                    work_mode = COALESCE(NULLIF(%s, ''), work_mode),
                    employment_type = COALESCE(NULLIF(%s, ''), employment_type),
                    experience_required = COALESCE(NULLIF(%s, ''), experience_required),
                    key_skills = COALESCE(%s::text[], key_skills),
                    salary = COALESCE(NULLIF(%s, ''), salary),
                    provider_metadata = %s::jsonb,
                    content_hash = COALESCE(NULLIF(%s, ''), content_hash),
                    retrieved_at = COALESCE(%s, retrieved_at),
                    last_seen_at = now()
                WHERE raw_listing_id = %s
                """,
                (
                    raw.get("source_id"),
                    raw.get("source_posting_id"),
                    raw.get("canonical_url"),
                    raw.get("job_title"),
                    raw.get("company"),
                    raw.get("location"),
                    raw.get("description"),
                    raw.get("work_mode"),
                    raw.get("employment_type"),
                    raw.get("experience_required"),
                    raw.get("key_skills") or [],
                    raw.get("salary"),
                    self._json(raw.get("provider_metadata")),
                    raw.get("content_hash"),
                    raw.get("retrieved_at"),
                    existing["raw_listing_id"],
                ),
            )
            return self._fetch_raw(existing["raw_listing_id"])  # type: ignore[return-value]

        self._execute(
            """
            INSERT INTO raw_listings (
                raw_listing_id, ingest_key, source_id, source_posting_id,
                canonical_url, job_title, company, location, description,
                work_mode, employment_type, experience_required, key_skills,
                salary, provider_metadata, content_hash, retrieved_at,
                first_seen_at, last_seen_at, identity_status,
                linked_opportunity_id
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::text[],
                %s, %s::jsonb, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()),
                %s, %s
            )
            ON CONFLICT (raw_listing_id) DO UPDATE SET
                ingest_key = EXCLUDED.ingest_key,
                source_id = EXCLUDED.source_id,
                source_posting_id = EXCLUDED.source_posting_id,
                canonical_url = EXCLUDED.canonical_url,
                job_title = EXCLUDED.job_title,
                company = EXCLUDED.company,
                location = EXCLUDED.location,
                description = EXCLUDED.description,
                work_mode = EXCLUDED.work_mode,
                employment_type = EXCLUDED.employment_type,
                experience_required = EXCLUDED.experience_required,
                key_skills = EXCLUDED.key_skills,
                salary = EXCLUDED.salary,
                provider_metadata = EXCLUDED.provider_metadata,
                content_hash = EXCLUDED.content_hash,
                retrieved_at = EXCLUDED.retrieved_at,
                last_seen_at = now()
            RETURNING raw_listing_id, identity_status, linked_opportunity_id
            """,
            (
                raw.get("raw_listing_id") or new_id("raw"),
                ingest_key,
                raw.get("source_id"),
                raw.get("source_posting_id"),
                raw.get("canonical_url"),
                raw.get("job_title"),
                raw.get("company"),
                raw.get("location"),
                raw.get("description"),
                raw.get("work_mode"),
                raw.get("employment_type"),
                raw.get("experience_required"),
                raw.get("key_skills") or [],
                raw.get("salary"),
                self._json(raw.get("provider_metadata")),
                raw.get("content_hash"),
                raw.get("retrieved_at"),
                raw.get("retrieved_at"),
                raw.get("retrieved_at"),
                raw.get("identity_status") or "unidentified",
                raw.get("linked_opportunity_id") or None,
            ),
        )
        row = self._fetch_one(
            "SELECT raw_listing_id FROM raw_listings WHERE ingest_key = %s",
            (ingest_key,),
        )
        if row is None:
            raise RepositoryError("raw listing upsert did not return a row")
        return self._fetch_raw(str(row["raw_listing_id"]))

    def _fetch_raw(self, raw_listing_id: str) -> dict[str, Any]:
        row = self._fetch_one(
            """
            SELECT raw_listing_id, ingest_key, source_id, source_posting_id,
                   canonical_url, job_title, company, location, description,
                   work_mode, employment_type, experience_required, key_skills,
                   salary, provider_metadata, content_hash, retrieved_at,
                   first_seen_at, last_seen_at, identity_status,
                   linked_opportunity_id
            FROM raw_listings
            WHERE raw_listing_id = %s
            """,
            (raw_listing_id,),
        )
        if row is None:
            raise RepositoryError(f"unknown raw listing: {raw_listing_id}")
        return row

    def resolve_raw_listing(
        self,
        raw_listing_id: str,
        *,
        opportunities: Sequence[Mapping[str, Any]] | None = None,
    ) -> IdentityDecision:
        raw = self._fetch_raw(raw_listing_id)
        pool = (
            list(opportunities)
            if opportunities is not None
            else self.list_opportunities()
        )
        status, candidates = derive_identity_candidates(raw, pool)

        if status == "linked" and len(candidates) == 1:
            opportunity_id = candidates[0]
            self._execute(
                """
                UPDATE raw_listings
                SET identity_status = 'linked',
                    linked_opportunity_id = %s
                WHERE raw_listing_id = %s
                """,
                (opportunity_id, raw_listing_id),
            )
            self.add_source(
                raw_listing_id,
                opportunity_id,
                source_id=str(raw.get("source_id") or ""),
                source_job_id=str(raw.get("source_posting_id") or ""),
                source_url=str(raw.get("canonical_url") or ""),
                is_primary=True,
                link_status="linked",
                link_evidence={"method": "source_posting_id_or_url"},
            )
            return IdentityDecision(
                raw_listing_id=raw_listing_id,
                status="linked",
                opportunity_id=opportunity_id,
                candidates=[opportunity_id],
            )

        if status == "ambiguous":
            existing = self._fetch_one(
                """
                SELECT review_id, status
                FROM identity_reviews
                WHERE raw_listing_id = %s
                ORDER BY created_at DESC, review_id DESC
                LIMIT 1
                """,
                (raw_listing_id,),
            )
            if existing is not None and _text(existing.get("status")) == "open":
                return IdentityDecision(
                    raw_listing_id=raw_listing_id,
                    status="ambiguous",
                    candidates=list(candidates),
                    review_id=_text(existing.get("review_id")),
                )
            if existing is not None and _text(existing.get("status")) in {
                "resolved",
                "rejected",
            }:
                return IdentityDecision(
                    raw_listing_id=raw_listing_id,
                    status="ambiguous",
                    candidates=list(candidates),
                    review_id=_text(existing.get("review_id")),
                )
            self._execute(
                """
                UPDATE raw_listings
                SET identity_status = 'ambiguous',
                    linked_opportunity_id = NULL
                WHERE raw_listing_id = %s
                """,
                (raw_listing_id,),
            )
            self.add_source(
                raw_listing_id,
                None,
                source_id=str(raw.get("source_id") or ""),
                source_job_id=str(raw.get("source_posting_id") or ""),
                source_url=str(raw.get("canonical_url") or ""),
                link_status="ambiguous",
                link_evidence={"candidate_ids": list(candidates)},
            )
            review_id = (
                "rev_"
                + hashlib.sha256(
                    f"{raw_listing_id}:{','.join(candidates)}".encode("utf-8")
                ).hexdigest()[:20]
            )
            self._execute(
                """
                INSERT INTO identity_reviews (
                    review_id, raw_listing_id, candidate_opportunity_id, reason,
                    status, evidence, resolution_evidence, created_at
                )
                VALUES (%s, %s, %s, 'ambiguous_match', 'open', %s::jsonb,
                        '{}'::jsonb, COALESCE(%s, now()))
                ON CONFLICT (raw_listing_id) WHERE status = 'open' DO NOTHING
                """,
                (
                    review_id,
                    raw_listing_id,
                    candidates[0] if candidates else None,
                    self._json({"candidate_ids": list(candidates)}),
                    raw.get("first_seen_at"),
                ),
            )
            return IdentityDecision(
                raw_listing_id=raw_listing_id,
                status="ambiguous",
                candidates=list(candidates),
                review_id=review_id,
            )

        self._execute(
            """
            UPDATE raw_listings
            SET identity_status = 'unidentified',
                linked_opportunity_id = NULL
            WHERE raw_listing_id = %s
            """,
            (raw_listing_id,),
        )
        self.add_source(
            raw_listing_id,
            None,
            source_id=str(raw.get("source_id") or ""),
            source_job_id=str(raw.get("source_posting_id") or ""),
            source_url=str(raw.get("canonical_url") or ""),
            link_status="unidentified",
            link_evidence={"reason": "insufficient_evidence"},
        )
        return IdentityDecision(raw_listing_id=raw_listing_id, status="unidentified")

    def upsert_opportunity(
        self,
        opportunity: Mapping[str, Any],
    ) -> dict[str, Any]:
        if not isinstance(opportunity, Mapping):
            raise ValueError("opportunity must be an object")

        record = dict(opportunity)
        opportunity_id = str(record.get("opportunity_id") or "").strip()
        if not opportunity_id:
            opportunity_id = new_id("opp")
            record["opportunity_id"] = opportunity_id

        canonical_url = normalize_url(
            record.get("canonical_url") or record.get("job_url") or ""
        )
        if canonical_url:
            record["canonical_url"] = canonical_url

        self._execute(
            """
            INSERT INTO opportunities (
                opportunity_id, canonical_url, job_title, company, location,
                description, work_mode, employment_type, experience_required,
                key_skills, salary, identity_method, identity_status,
                ambiguity_flag, first_seen_at, last_seen_at, legacy_metadata
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::text[], %s,
                %s, %s, %s, COALESCE(%s, now()), COALESCE(%s, now()), %s::jsonb
            )
            ON CONFLICT (opportunity_id) DO UPDATE SET
                canonical_url = EXCLUDED.canonical_url,
                job_title = EXCLUDED.job_title,
                company = EXCLUDED.company,
                location = EXCLUDED.location,
                description = EXCLUDED.description,
                work_mode = EXCLUDED.work_mode,
                employment_type = EXCLUDED.employment_type,
                experience_required = EXCLUDED.experience_required,
                key_skills = EXCLUDED.key_skills,
                salary = EXCLUDED.salary,
                identity_method = EXCLUDED.identity_method,
                identity_status = EXCLUDED.identity_status,
                ambiguity_flag = EXCLUDED.ambiguity_flag,
                last_seen_at = now()
            RETURNING opportunity_id
            """,
            (
                opportunity_id,
                canonical_url or None,
                record.get("job_title"),
                record.get("company"),
                record.get("location"),
                record.get("description"),
                record.get("work_mode"),
                record.get("employment_type"),
                record.get("experience_required"),
                record.get("key_skills") or [],
                record.get("salary"),
                record.get("identity_method") or "conservative_combined_key",
                record.get("identity_status") or "confirmed",
                bool(record.get("ambiguity_flag", False)),
                record.get("first_seen_at"),
                record.get("last_seen_at"),
                self._json(record.get("legacy_metadata")),
            ),
        )

        if canonical_url and not self._has_alias(
            opportunity_id, "canonical_url", canonical_url
        ):
            self.add_alias(
                opportunity_id,
                "canonical_url",
                canonical_url,
                is_current=True,
            )

        for source in record.get("sources", []) or []:
            if isinstance(source, Mapping):
                self.add_source(
                    str(source.get("raw_listing_id") or ""),
                    opportunity_id,
                    source_id=str(source.get("source_id") or ""),
                    source_job_id=str(source.get("source_job_id") or ""),
                    source_url=normalize_url(source.get("source_url")),
                    is_primary=bool(source.get("is_primary", False)),
                    link_status=str(source.get("link_status") or "linked"),
                    link_evidence=source.get("link_evidence"),
                )

        fetched = self.get_opportunity(opportunity_id)
        if fetched is None:
            raise RepositoryError("opportunity upsert did not return a row")
        return fetched

    def _has_alias(
        self,
        opportunity_id: str,
        alias_type: str,
        alias_value: str,
    ) -> bool:
        row = self._fetch_one(
            """
            SELECT 1
            FROM opportunity_aliases
            WHERE opportunity_id = %s
              AND alias_type = %s
              AND alias_value = %s
              AND is_current
            LIMIT 1
            """,
            (opportunity_id, alias_type, alias_value),
        )
        return row is not None

    def get_opportunity(
        self,
        opportunity_id: str,
    ) -> dict[str, Any] | None:
        row = self._fetch_one(
            """
            SELECT opportunity_id, canonical_url, job_title, company, location,
                   description, work_mode, employment_type, experience_required,
                   key_skills, salary, identity_method, identity_status,
                   ambiguity_flag, first_seen_at, last_seen_at, legacy_metadata
            FROM opportunities
            WHERE opportunity_id = %s
            """,
            (opportunity_id,),
        )
        if row is None:
            return None
        row["aliases"] = self.list_aliases(opportunity_id)
        return row

    def get_raw_listings(
        self, raw_listing_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        ids = list(dict.fromkeys(str(item).strip() for item in raw_listing_ids if str(item).strip()))
        if not ids:
            return []
        rows = self._fetch_all(
            """
            SELECT raw_listing_id, ingest_key, source_id, source_posting_id,
                   canonical_url, job_title, company, location, description,
                   work_mode, employment_type, experience_required, key_skills,
                   salary, provider_metadata, content_hash, retrieved_at,
                   first_seen_at, last_seen_at, identity_status,
                   linked_opportunity_id
            FROM raw_listings
            WHERE raw_listing_id = ANY(%s::text[])
            ORDER BY raw_listing_id
            """,
            (ids,),
        )
        if len(rows) != len(ids):
            found = {str(row["raw_listing_id"]) for row in rows}
            missing = sorted(set(ids) - found)
            raise RepositoryError("unknown raw listings in persisted scope: " + ", ".join(missing))
        return rows

    def list_source_provenance(
        self, raw_listing_ids: Sequence[str]
    ) -> list[dict[str, Any]]:
        ids = list(dict.fromkeys(str(item).strip() for item in raw_listing_ids if str(item).strip()))
        if not ids:
            return []
        return self._fetch_all(
            """
            SELECT provenance_id, raw_listing_id, opportunity_id, source_id,
                   source_job_id, source_url, is_primary, link_status,
                   link_evidence, first_seen_at, last_seen_at
            FROM opportunity_sources
            WHERE raw_listing_id = ANY(%s::text[])
            ORDER BY raw_listing_id, provenance_id
            """,
            (ids,),
        )

    def list_opportunities(self) -> list[dict[str, Any]]:
        rows = self._fetch_all(
            """
            SELECT opportunity_id, canonical_url, job_title, company, location,
                   description, work_mode, employment_type, experience_required,
                   key_skills, salary, identity_method, identity_status,
                   ambiguity_flag, first_seen_at, last_seen_at, legacy_metadata
            FROM opportunities
            ORDER BY first_seen_at, opportunity_id
            """
        )
        for row in rows:
            row["aliases"] = self.list_aliases(row["opportunity_id"])
        return rows

    def list_aliases(self, opportunity_id: str) -> list[dict[str, Any]]:
        return self._fetch_all(
            """
            SELECT alias_id, opportunity_id, alias_type, alias_value, is_current
            FROM opportunity_aliases
            WHERE opportunity_id = %s
            ORDER BY alias_id
            """,
            (opportunity_id,),
        )

    def add_alias(
        self,
        opportunity_id: str,
        alias_type: str,
        alias_value: str,
        *,
        is_current: bool = True,
    ) -> None:
        if not opportunity_id or not alias_type or not alias_value:
            raise RepositoryError("opportunity, alias type, and value are required")

        if alias_type == "canonical_url":
            alias_value = normalize_url(alias_value)
        else:
            alias_value = str(alias_value).strip()

        if not alias_value:
            raise RepositoryError("alias value must not be blank")

        self._execute(
            """
            INSERT INTO opportunity_aliases (
                opportunity_id, alias_type, alias_value, is_current
            )
            VALUES (%s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            """,
            (opportunity_id, alias_type, alias_value, bool(is_current)),
        )

    def add_source(
        self,
        raw_listing_id: str,
        opportunity_id: str | None,
        *,
        source_id: str,
        source_job_id: str = "",
        source_url: str = "",
        is_primary: bool = False,
        link_status: str = "linked",
        link_evidence: Mapping[str, Any] | None = None,
    ) -> None:
        if not raw_listing_id:
            raise RepositoryError("raw listing id is required")
        if opportunity_id is not None and not opportunity_id:
            opportunity_id = None
        if opportunity_id is not None and link_status != "linked":
            raise RepositoryError(
                "a linked source requires an opportunity id and link_status=linked"
            )

        self._execute(
            """
            INSERT INTO opportunity_sources (
                raw_listing_id, opportunity_id, source_id, source_job_id,
                source_url, is_primary, link_status, link_evidence
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)
            ON CONFLICT DO NOTHING
            """,
            (
                raw_listing_id,
                opportunity_id,
                source_id,
                source_job_id,
                source_url or None,
                bool(is_primary),
                link_status,
                self._json(link_evidence),
            ),
        )

    def has_material_unresolved_identity(self) -> bool:
        """True when an open ambiguous/unidentified review exists.

        A raw listing with only closed reviews is not material. A raw listing
        with no review at all is treated as material because its disposition
        lacks an explicit resolution.
        """

        raws = self._fetch_all(
            "SELECT raw_listing_id, identity_status FROM raw_listings"
        )
        reviews = self._fetch_all(
            "SELECT raw_listing_id, status FROM identity_reviews"
        )
        open_by_raw: dict[str, bool] = {}
        for review in reviews:
            raw_id = _text(review.get("raw_listing_id"))
            open_by_raw[raw_id] = open_by_raw.get(raw_id, False) or (
                _text(review.get("status")) == "open"
            )
        for raw in raws:
            if _text(raw.get("identity_status")) not in {
                "ambiguous",
                "unidentified",
            }:
                continue
            raw_id = _text(raw.get("raw_listing_id"))
            if raw_id not in open_by_raw or open_by_raw.get(raw_id, False):
                return True
        return False

    def close_identity_review(
        self,
        review_id: str,
        closure_reason: str,
        *,
        evidence: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Close an open review with a valid documented closure reason."""

        if not closure_reason_valid(closure_reason):
            raise RepositoryError(f"invalid closure reason: {closure_reason!r}")
        review = self._fetch_one(
            """
            SELECT review_id, raw_listing_id, status, evidence,
                   resolution_evidence, created_at, resolved_at
            FROM identity_reviews
            WHERE review_id = %s
            """,
            (review_id,),
        )
        if review is None:
            raise RepositoryError(f"unknown identity review: {review_id}")
        if _text(review.get("status")) != "open":
            raise RepositoryError(f"identity review is not open: {review_id}")
        updated = self._execute(
            """
            UPDATE identity_reviews
            SET status = 'resolved',
                resolution_evidence = %s::jsonb,
                resolved_at = now()
            WHERE review_id = %s
              AND status = 'open'
            """,
            (
                self._json(evidence or {"closure_reason": closure_reason}),
                review_id,
            ),
        )
        if updated != 1:
            raise RepositoryError(f"identity review is not open: {review_id}")
        fresh = self._fetch_one(
            """
            SELECT review_id, raw_listing_id, status, evidence,
                   resolution_evidence, created_at, resolved_at
            FROM identity_reviews
            WHERE review_id = %s
            """,
            (review_id,),
        )
        if fresh is None:
            raise RepositoryError(f"unknown identity review: {review_id}")
        return fresh

    def coverage_counts(self) -> dict[str, int | bool]:
        row = self._fetch_one(
            """
            SELECT
                COUNT(*)::int AS raw_listings,
                COUNT(*) FILTER (WHERE identity_status = 'linked')::int AS linked,
                COUNT(*) FILTER (WHERE identity_status = 'ambiguous')::int AS ambiguous,
                COUNT(*) FILTER (WHERE identity_status = 'unidentified')::int AS unidentified,
                (SELECT COUNT(*)::int FROM opportunities)::int AS confirmed_opportunities,
                (SELECT COUNT(*)::int FROM identity_reviews
                 WHERE status = 'open')::int AS open_identity_reviews,
                (SELECT COUNT(*)::int FROM identity_reviews
                 WHERE status IN ('resolved', 'rejected'))::int AS closed_identity_reviews,
                EXISTS (
                    SELECT 1
                    FROM raw_listings raw
                    WHERE raw.identity_status IN ('ambiguous', 'unidentified')
                      AND (
                          NOT EXISTS (
                              SELECT 1 FROM identity_reviews review
                              WHERE review.raw_listing_id = raw.raw_listing_id
                          )
                          OR EXISTS (
                              SELECT 1 FROM identity_reviews review
                              WHERE review.raw_listing_id = raw.raw_listing_id
                                AND review.status = 'open'
                          )
                      )
                ) AS material_unresolved_identity
            FROM raw_listings
            """
        )
        if row is None:
            return {
                "raw_listings": 0,
                "linked": 0,
                "ambiguous": 0,
                "unidentified": 0,
                "confirmed_opportunities": 0,
                "open_identity_reviews": 0,
                "closed_identity_reviews": 0,
                "material_unresolved_identity": False,
            }
        counts = {key: int(value) for key, value in row.items()}
        counts["material_unresolved_identity"] = bool(
            row.get("material_unresolved_identity")
        )
        return counts
