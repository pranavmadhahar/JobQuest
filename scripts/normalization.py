"""Deterministic raw-listing normalization and identity keys.

This module is deliberately free of database, HTTP, LLM, and provider
dependencies. It can be used by the PostgreSQL pipeline and by offline tests
without any external service access.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


TRACKING_QUERY_PREFIXES = ("utm_",)
TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "source",
    "ts",
}

IDENTITY_STATUSES = {"linked", "ambiguous", "unidentified"}
CLOSURE_REASONS = {
    "confirmed_duplicate",
    "confirmed_irrelevant",
    "invalid_record",
    "withdrawn",
}
OPEN_REVIEW_REASONS = {
    "ambiguous_match",
    "insufficient_evidence",
    "source_unavailable",
}


def _pick(raw: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        value = raw.get(name)
        if value is not None and _text(value) != "":
            return value
    return None


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()


def normalize_text(value: Any) -> str:
    """Collapse whitespace and trim text without casefolding it."""

    return re.sub(r"\s+", " ", _text(value)).strip()


def normalize_key_text(value: Any) -> str:
    """Casefold and collapse text for deterministic matching keys."""

    return normalize_text(value).casefold()


def _clean_host(host: str | None) -> str:
    return (host or "").strip().lower().rstrip(".")


def normalize_url(url: Any) -> str:
    """Return a stable, display-safe URL.

    The canonical form lowercases scheme/host, removes default ports, drops
    fragments, removes common tracking query parameters, sorts remaining query
    parameters, and removes a single trailing slash from the path. It does not
    invent or repair otherwise malformed URLs.
    """

    if url is None:
        return ""

    text = normalize_text(url)
    if not text:
        return ""

    try:
        parsed = urlsplit(text)
    except ValueError:
        return text

    scheme = parsed.scheme.strip().lower()
    host = _clean_host(parsed.hostname)
    if not scheme or not host:
        return text

    try:
        port = parsed.port
    except ValueError:
        port = None

    if port is not None and not (
        (scheme == "http" and port == 80)
        or (scheme == "https" and port == 443)
    ):
        netloc = f"{host}:{port}"
    else:
        netloc = host

    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/") or "/"

    query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
    filtered = [
        (key, value)
        for key, value in query_pairs
        if not key.lower().startswith(TRACKING_QUERY_PREFIXES)
        and key.lower() not in TRACKING_QUERY_KEYS
    ]
    filtered.sort(key=lambda item: (item[0].casefold(), item[1]))

    return urlunsplit(
        (scheme, netloc, path, urlencode(filtered, doseq=True), "")
    )


def extract_posting_id(value: Any) -> str:
    """Extract a source posting ID from a direct value or URL query."""

    if value is None:
        return ""

    if isinstance(value, (list, tuple)):
        values = [_text(item) for item in value if _text(item)]
        return "|".join(sorted({extract_posting_id(item) for item in values} if values else []))

    text = _text(value)
    if not text:
        return ""

    if text.lower().startswith(("http://", "https://")):
        try:
            parsed = urlsplit(text)
        except ValueError:
            return ""
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        for key in (
            "postingId",
            "jobId",
            "job_id",
            "positionId",
            "reqid",
            "source_job_id",
        ):
            if query.get(key):
                return _text(query[key])
        return ""

    return text


def source_posting_id_key(value: Any) -> str:
    """Return a casefolded posting-ID key, or an empty string."""

    return normalize_key_text(extract_posting_id(value))


def content_hash(raw: Mapping[str, Any]) -> str:
    """Hash the stable identity/content fields of a raw listing."""

    payload = {
        "title": normalize_text(_pick(raw, "job_title", "title")),
        "company": normalize_text(_pick(raw, "company", "employer")),
        "location": normalize_text(_pick(raw, "location")),
        "url": normalize_url(_pick(raw, "job_url", "url", "original_url")),
        "description": normalize_text(
            _pick(
                raw,
                "job_description",
                "description",
                "snippet",
                "summary",
            )
        ),
        "employment_type": normalize_text(
            _pick(raw, "employment_type", "job_type")
        ),
        "work_mode": normalize_text(_pick(raw, "work_mode", "work_arrangement")),
        "experience_required": normalize_text(
            _pick(raw, "experience_required", "experience")
        ),
        "key_skills": normalize_text(_pick(raw, "key_skills", "skills")),
    }
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_ingest_key(
    *,
    source_id: str,
    source_posting_id: str = "",
    canonical_url: str = "",
    raw: Mapping[str, Any] | None = None,
) -> str:
    """Build a stable ingest key.

    Source posting ID wins when available, then canonical URL, then a content
    hash. This makes retries and page repeats idempotent without silently
    merging distinct content that merely shares a title/company/location.
    """

    source_id = normalize_text(source_id)
    posting_id = source_posting_id_key(source_posting_id)
    url = normalize_url(canonical_url)

    if posting_id:
        return f"posting:{source_id.casefold()}:{posting_id.casefold()}"
    if url:
        return f"url:{source_id.casefold()}:{url.casefold()}"

    if raw is None:
        raw = {}

    digest = content_hash(raw)
    return f"content:{source_id.casefold()}:{digest}"


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def _list_or_text(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def normalize_raw_listing(
    raw: Mapping[str, Any],
    *,
    source_id: str | None = None,
    source_job_id: str | None = None,
    retrieved_at: str | None = None,
) -> dict[str, Any]:
    """Normalize an adapter record into a persistent raw-listing shape.

    The returned dict is intentionally plain JSON-safe data. Identity status is
    set to ``unidentified`` until the identity resolver links it; a raw listing
    must never be dropped when its identity is ambiguous or unknown.
    """

    if not isinstance(raw, Mapping):
        raise ValueError("raw listing must be an object")

    source_id_value = _text(source_id or _pick(raw, "source_id", "source"))
    posting_id = source_job_id or _pick(
        raw,
        "source_posting_id",
        "source_job_id",
        "posting_id",
    )
    posting_id = extract_posting_id(posting_id)

    job_url = normalize_url(
        _pick(raw, "job_url", "url", "original_url", "link")
    )
    canonical_url = job_url
    title = normalize_text(
        _pick(raw, "job_title", "title", "position")
    )
    company = normalize_text(
        _pick(raw, "company", "employer", "organization")
    )
    location = normalize_text(_pick(raw, "location", "city", "work_location"))
    description = normalize_text(
        _pick(
            raw,
            "job_description",
            "description",
            "snippet",
            "summary",
        )
    )

    if not title:
        raise ValueError("raw listing is missing job title")
    # Company is not a scope gate. A missing company is a data gap that identity
    # resolution and assessment must account for explicitly; rejecting the whole
    # listing here would make one absent field invalidate the entire scope.
    # A missing job title remains invalid: without a title there is no usable
    # opportunity identity or assessment target.

    canonical_url = job_url
    ingest_key = compute_ingest_key(
        source_id=source_id_value,
        source_posting_id=posting_id,
        canonical_url=canonical_url,
        raw=raw,
    )

    skills = _list_or_text(
        _pick(raw, "key_skills", "skills", "technologies")
    )

    return {
        "raw_listing_id": "",
        "source_id": source_id_value,
        "source_posting_id": posting_id,
        "canonical_url": canonical_url,
        "job_title": title,
        "company": company,
        "location": location,
        "description": description,
        "work_mode": normalize_text(_pick(raw, "work_mode", "work_arrangement")),
        "employment_type": normalize_text(
            _pick(raw, "employment_type", "job_type")
        ),
        "experience_required": normalize_text(
            _pick(raw, "experience_required", "experience")
        ),
        "key_skills": skills,
        "salary": normalize_text(_pick(raw, "salary", "compensation")),
        "technical_alignment": normalize_text(
            _pick(raw, "technical_alignment", "technical")
        ),
        "experience_eligibility": normalize_text(
            _pick(raw, "experience_eligibility", "experience")
        ),
        "experience_flexibility": normalize_text(
            _pick(raw, "experience_flexibility", "flexibility")
        ),
        "employer_attribution": normalize_text(
            _pick(raw, "employer_attribution", "employer_source")
        ),
        "confidence": normalize_text(
            _pick(raw, "confidence", "assessment_confidence")
        ),
        "l2_outcome": normalize_text(_pick(raw, "l2_outcome")),
        "l2_exclusion_rule_id": normalize_text(
            _pick(raw, "l2_exclusion_rule_id", "l2_rule_id")
        ),
        "l2_reason_codes": _list_or_text(
            _pick(raw, "l2_reason_codes", "l2_reason_code")
        ),
        "l2_evidence": raw.get("l2_evidence") or raw.get("l2_evidence_dict"),
        "l2_processing_reason": normalize_text(
            _pick(raw, "l2_processing_reason", "l2_processing_reason_code")
        ),
        "l2_missing_information": _list_or_text(
            _pick(raw, "l2_missing_information", "l2_missing_info")
        ),
        "l2_retryable": _as_bool(raw.get("l2_retryable")),
        "l2_review_required": _as_bool(
            raw.get("l2_review_required", raw.get("l2_review_required_flag"))
        ),
        "provider_metadata": {
            key: value
            for key, value in raw.items()
            if key
            in {
                "provider",
                "provider_metadata",
                "request_id",
                "retrieved_at",
                "usage",
                "pagination",
                "metadata",
            }
        },
        "retrieved_at": retrieved_at or normalize_text(
            _pick(raw, "retrieved_at", "fetched_at")
        ),
        "content_hash": content_hash(raw),
        "ingest_key": ingest_key,
        "identity_status": "unidentified",
        "linked_opportunity_id": "",
        "first_seen_at": retrieved_at or "",
        "last_seen_at": retrieved_at or "",
    }


def _descriptions_compatible(
    raw_description: Any,
    opportunity_description: Any,
) -> bool:
    """Conservative description check for a combined key match.

    A combined title/company/location match is not enough on its own when both
    descriptions are present and materially different. Missing descriptions are
    treated as compatible because absence cannot prove a separate listing.
    """

    left = normalize_text(raw_description)
    right = normalize_text(opportunity_description)
    if not left or not right:
        return True
    if left.casefold() == right.casefold():
        return True
    ratio = difflib.SequenceMatcher(
        None, left.casefold(), right.casefold()
    ).ratio()
    return ratio >= 0.90


def derive_identity_candidates(
    raw: Mapping[str, Any],
    opportunities: Iterable[Mapping[str, Any]] = (),
) -> tuple[str, list[str]]:
    """Return an identity status and candidate opportunity IDs.

    Matching is conservative: exact source posting ID, canonical URL, or a
    combined title/company/location key. URL and posting-ID evidence must agree;
    a combined key is used only when it resolves to one compatible candidate.
    Multiple plausible candidates or materially different descriptions remain
    ambiguous; no speculative merge is performed.
    """

    if not isinstance(raw, Mapping):
        raise ValueError("raw listing must be an object")

    posting_key = source_posting_id_key(
        _pick(raw, "source_posting_id", "source_job_id", "posting_id")
    )
    url = normalize_url(
        _pick(raw, "job_url", "url", "original_url", "canonical_url")
    )
    title = normalize_key_text(_pick(raw, "job_title", "title"))
    company = normalize_key_text(_pick(raw, "company", "employer"))
    location = normalize_key_text(_pick(raw, "location"))

    url_candidates: list[str] = []
    posting_candidates: list[str] = []
    compatible_combined: list[str] = []
    incompatible_combined: list[str] = []

    def add_unique(values: list[str], candidate: str) -> None:
        if candidate not in values:
            values.append(candidate)

    for opportunity in opportunities:
        if not isinstance(opportunity, Mapping):
            continue

        opportunity_id = str(
            opportunity.get("opportunity_id")
            or opportunity.get("id")
            or ""
        ).strip()
        if not opportunity_id:
            continue

        url_match = False
        posting_match = False

        if posting_key:
            for alias in opportunity.get("aliases", []) or []:
                if not isinstance(alias, Mapping):
                    continue
                if (
                    alias.get("alias_type") == "source_posting_id"
                    and source_posting_id_key(alias.get("alias_value"))
                    == posting_key
                ):
                    posting_match = True
                    break

        if url:
            for alias in opportunity.get("aliases", []) or []:
                if not isinstance(alias, Mapping):
                    continue
                if (
                    alias.get("alias_type") == "canonical_url"
                    and normalize_url(alias.get("alias_value")) == url
                ):
                    url_match = True
                    break

        combined_match = False
        combined = (title, company, location)
        if all(combined):
            candidate_key = (
                normalize_key_text(
                    opportunity.get("job_title") or opportunity.get("title")
                ),
                normalize_key_text(
                    opportunity.get("company") or opportunity.get("employer")
                ),
                normalize_key_text(opportunity.get("location")),
            )
            combined_match = candidate_key == combined

        compatible = _descriptions_compatible(
            raw.get("description"), opportunity.get("description")
        )

        if url_match or posting_match:
            if not combined_match and all(combined):
                add_unique(incompatible_combined, opportunity_id)

        if url_match:
            add_unique(url_candidates, opportunity_id)
        if posting_match:
            add_unique(posting_candidates, opportunity_id)
        if combined_match:
            if compatible:
                add_unique(compatible_combined, opportunity_id)
            else:
                add_unique(incompatible_combined, opportunity_id)

    raw_url = bool(url)
    raw_posting = bool(posting_key)

    def decide(candidates: list[str]) -> tuple[str, list[str]]:
        if not candidates:
            return "unidentified", []
        if len(candidates) == 1 and not any(
            candidate in incompatible_combined for candidate in candidates
        ):
            return "linked", candidates
        return "ambiguous", candidates

    if raw_url and raw_posting:
        # Both strong identifiers must agree. If either one has no match, the
        # evidence does not establish agreement, so a partial match must not
        # link.
        if (
            url_candidates
            and posting_candidates
            and set(url_candidates) == set(posting_candidates)
        ):
            return decide(url_candidates)
        candidates = list(
            dict.fromkeys(
                url_candidates
                + posting_candidates
                + compatible_combined
                + incompatible_combined
            )
        )
        return ("ambiguous", candidates) if candidates else ("unidentified", [])

    if raw_url:
        candidates = list(
            dict.fromkeys(url_candidates + compatible_combined + incompatible_combined)
        )
        if not candidates:
            return "unidentified", []
        return decide(candidates)

    if raw_posting:
        candidates = list(
            dict.fromkeys(posting_candidates + compatible_combined + incompatible_combined)
        )
        if not candidates:
            return "unidentified", []
        return decide(candidates)

    if incompatible_combined and not compatible_combined:
        return "ambiguous", incompatible_combined
    candidates = compatible_combined if not incompatible_combined else compatible_combined + incompatible_combined
    return decide(candidates)


def closure_reason_valid(reason: str) -> bool:
    return normalize_text(reason) in CLOSURE_REASONS


def open_review_reason_valid(reason: str) -> bool:
    return normalize_text(reason) in OPEN_REVIEW_REASONS
