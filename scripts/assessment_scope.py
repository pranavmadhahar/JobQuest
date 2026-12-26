"""Canonical fingerprints and immutable snapshots for persisted assessment scope."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping, Sequence


_PERSISTED_RAW_FIELDS = (
    "raw_listing_id",
    "source_id",
    "source_posting_id",
    "canonical_url",
    "job_title",
    "company",
    "location",
    "description",
    "work_mode",
    "employment_type",
    "experience_required",
    "key_skills",
    "salary",
    "provider_metadata",
    "content_hash",
    "retrieved_at",
    "first_seen_at",
    "last_seen_at",
    "identity_status",
    "linked_opportunity_id",
)

_PROVENANCE_FIELDS = (
    "provenance_id",
    "raw_listing_id",
    "opportunity_id",
    "source_id",
    "source_job_id",
    "source_url",
    "is_primary",
    "link_status",
    "link_evidence",
    "first_seen_at",
    "last_seen_at",
)


def _stable_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def assessment_context_fingerprint(payload: Mapping[str, Any]) -> str:
    """Hash the exact context inputs used by the established scope contract."""

    context = {
        "candidate": payload.get("candidate"),
        "preferences": payload.get("preferences"),
        "manifest": payload.get("manifest"),
        "l1_rules": payload.get("l1_rules"),
        "candidate_id": str(payload.get("candidate_id") or "candidate"),
        "policy_id": str(payload.get("policy_id") or "policy"),
    }
    return _stable_hash(context)


def persisted_scope_fingerprint(
    raw_records: Sequence[Mapping[str, Any]],
    provenance_rows: Sequence[Mapping[str, Any]],
) -> str:
    """Fingerprint persisted rows without reconstructing or ingesting a raw payload.

    The versioned envelope intentionally differs from the caller-payload
    fingerprint used by ``_scope_snapshot``. It covers the complete persisted
    raw record and all its source-provenance rows while preserving multiplicity.
    """

    raw_by_id: dict[str, Mapping[str, Any]] = {}
    for record in raw_records:
        raw_id = str(record.get("raw_listing_id") or "").strip()
        if not raw_id:
            raise ValueError("persisted raw record requires raw_listing_id")
        if raw_id in raw_by_id:
            raise ValueError("raw listing IDs must be unique")
        raw_by_id[raw_id] = record
    if not raw_by_id:
        raise ValueError("persisted raw scope must not be empty")

    sources_by_raw: dict[str, list[Mapping[str, Any]]] = {
        raw_id: [] for raw_id in raw_by_id
    }
    for source in provenance_rows:
        raw_id = str(source.get("raw_listing_id") or "").strip()
        if raw_id not in sources_by_raw:
            raise ValueError("provenance row is outside persisted raw scope")
        sources_by_raw[raw_id].append(source)

    material: list[dict[str, Any]] = []
    for raw_id in sorted(raw_by_id):
        record = raw_by_id[raw_id]
        sources = sources_by_raw[raw_id]
        if not sources:
            raise ValueError(
                f"raw listing {raw_id} requires one primary linked provenance"
            )
        primary = [source for source in sources if source.get("is_primary") is True]
        if len(primary) != 1:
            raise ValueError(
                f"raw listing {raw_id} requires exactly one primary provenance"
            )
        linked_id = str(record.get("linked_opportunity_id") or "").strip()
        if record.get("identity_status") != "linked" or not linked_id:
            raise ValueError(f"raw listing {raw_id} is not identity-resolved")
        canonical_sources: list[dict[str, Any]] = []
        for source in sources:
            if source.get("link_status") != "linked":
                raise ValueError(f"raw listing {raw_id} has non-linked provenance")
            source_opportunity = str(source.get("opportunity_id") or "").strip()
            if source_opportunity != linked_id:
                raise ValueError(
                    f"raw listing {raw_id} provenance disagrees with its identity link"
                )
            if str(source.get("source_id") or "") != str(record.get("source_id") or ""):
                raise ValueError(f"raw listing {raw_id} source ID disagrees with provenance")
            if str(source.get("source_job_id") or "") != str(record.get("source_posting_id") or ""):
                raise ValueError(
                    f"raw listing {raw_id} source posting ID disagrees with provenance"
                )
            if str(source.get("source_url") or "") != str(record.get("canonical_url") or ""):
                raise ValueError(f"raw listing {raw_id} source URL disagrees with provenance")
            canonical_sources.append(
                {key: source.get(key) for key in _PROVENANCE_FIELDS}
            )
        canonical_sources.sort(
            key=lambda item: (
                str(item.get("provenance_id") or ""),
                str(item.get("source_id") or ""),
                str(item.get("source_job_id") or ""),
            )
        )
        material.append(
            {
                "raw": {key: record.get(key) for key in _PERSISTED_RAW_FIELDS},
                "provenance": canonical_sources,
            }
        )

    return _stable_hash(
        {
            "algorithm": "jobquest-persisted-raw-scope-v1",
            "records": material,
        }
    )
