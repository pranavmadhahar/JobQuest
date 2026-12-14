"""Three independent URL statuses and employer-research trigger handling.

The module contains no HTTP calls. It maps explicit attempt evidence to the
frozen statuses and keeps accessibility, listing activity, and application
destination separate. A blocked request is inconclusive, not invalid.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence


ACCESSIBILITY_VALUES = {
    "not_provided",
    "not_checked",
    "reachable",
    "inaccessible",
    "blocked_or_challenged",
    "unknown",
}
LISTING_ACTIVITY_VALUES = {"active", "inactive", "unknown"}
APPLICATION_DESTINATION_VALUES = {
    "verified_accepting",
    "not_accepting_or_closed",
    "not_provided",
    "not_checked",
    "unreachable_or_blocked",
    "unknown",
}

EMPLOYER_FLEXIBILITY_VALUES = {
    "Explicit",
    "Supporting",
    "No evidence found",
    "Contrary",
    "Unclear",
}
EXPERIENCE_ALTERNATIVES_VALUES = {
    "Flexible",
    "Equivalent accepted",
    "Context-dependent",
    "Unclear",
}


class VerificationError(ValueError):
    """Raised when URL or research evidence violates the frozen schema."""


@dataclass
class URLAttempt:
    dimension: str
    attempted: bool
    outcome: str
    http_status: int | None = None
    blocked_reason: str = ""
    error_category: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class URLVerification:
    opportunity_id: str
    job_url: str
    accessibility: str
    listing_activity: str
    application_destination: str
    attempts: list[Any] = field(default_factory=list)
    omission_recorded: bool = False
    checked_at: str = ""

    def __post_init__(self) -> None:
        if self.accessibility not in ACCESSIBILITY_VALUES:
            raise VerificationError(
                f"invalid accessibility status: {self.accessibility!r}"
            )
        if self.listing_activity not in LISTING_ACTIVITY_VALUES:
            raise VerificationError(
                f"invalid listing activity: {self.listing_activity!r}"
            )
        if self.application_destination not in APPLICATION_DESTINATION_VALUES:
            raise VerificationError(
                "invalid application destination: "
                f"{self.application_destination!r}"
            )
        if not self.job_url and self.accessibility != "not_provided":
            raise VerificationError(
                "a missing URL must use accessibility=not_provided"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "opportunity_id": self.opportunity_id,
            "job_url": self.job_url,
            "accessibility": self.accessibility,
            "listing_activity": self.listing_activity,
            "application_destination": self.application_destination,
            "attempts": [attempt.__dict__ for attempt in self.attempts],
            "omission_recorded": self.omission_recorded,
            "checked_at": self.checked_at,
        }


def _coerce_attempt(
    item: URLAttempt | Mapping[str, Any],
    index: int,
) -> URLAttempt:
    if isinstance(item, URLAttempt):
        return item
    if not isinstance(item, Mapping):
        raise VerificationError(
            f"verification attempt {index} must be a URLAttempt or object"
        )
    dimension = str(item.get("dimension") or "").strip()
    if not dimension:
        raise VerificationError(f"verification attempt {index} has no dimension")
    attempted = item.get("attempted")
    if not isinstance(attempted, bool):
        raise VerificationError(
            f"verification attempt {index}.attempted must be a boolean"
        )
    outcome = str(item.get("outcome") or "").strip()
    if not outcome:
        raise VerificationError(f"verification attempt {index} has no outcome")
    http_status = item.get("http_status")
    if http_status is not None and (
        isinstance(http_status, bool) or not isinstance(http_status, int)
    ):
        raise VerificationError(
            f"verification attempt {index}.http_status must be an integer or null"
        )
    for key in ("blocked_reason", "error_category"):
        if key in item and not isinstance(item[key], str):
            raise VerificationError(f"verification attempt {index}.{key} must be a string")
    evidence = item.get("evidence")
    if evidence is not None and not isinstance(evidence, Mapping):
        raise VerificationError(f"verification attempt {index}.evidence must be an object")
    return URLAttempt(
        dimension=dimension,
        attempted=attempted,
        outcome=outcome,
        http_status=http_status,
        blocked_reason=str(item.get("blocked_reason") or ""),
        error_category=str(item.get("error_category") or ""),
        evidence=dict(evidence or {}),
    )


def _attempt_map(
    attempts: Sequence[URLAttempt | Mapping[str, Any]],
) -> dict[str, URLAttempt]:
    result: dict[str, URLAttempt] = {}
    for index, item in enumerate(attempts):
        attempt = _coerce_attempt(item, index)
        result[attempt.dimension] = attempt
    return result


def assess_accessibility(
    *,
    job_url: str,
    attempts: Sequence[URLAttempt | Mapping[str, Any]],
) -> str:
    if not job_url:
        return "not_provided"

    by_dimension = _attempt_map(attempts)
    attempt = by_dimension.get("accessibility")
    if attempt is None or not attempt.attempted:
        return "not_checked"

    if attempt.blocked_reason or attempt.error_category == "blocked_or_challenged":
        return "blocked_or_challenged"

    status = attempt.http_status
    if status is not None:
        if 200 <= status < 400:
            return "reachable"
        if status in {404, 410}:
            # A response is not proof of inactivity; accessibility is reachable.
            return "reachable"
        if 400 <= status < 500:
            return "inaccessible"
        if status >= 500:
            return "unknown"

    if attempt.error_category in {"network_error", "timeout"}:
        return "inaccessible"
    if attempt.error_category:
        return "unknown"
    return "unknown"


def assess_listing_activity(
    *,
    job_url: str,
    attempts: Sequence[URLAttempt | Mapping[str, Any]],
    context: Mapping[str, Any] | None = None,
) -> str:
    if not job_url:
        return "unknown"

    by_dimension = _attempt_map(attempts)
    attempt = by_dimension.get("listing_activity")
    if attempt is None or not attempt.attempted:
        # Listing activity may be inferred from a supported 404/410 on the
        # accessibility attempt only when the context confirms it is the listing.
        accessibility = by_dimension.get("accessibility")
        if (
            accessibility is not None
            and accessibility.http_status in {404, 410}
            and bool((context or {}).get("listing_specific_404"))
        ):
            return "inactive"
        return "unknown"

    outcome = attempt.outcome.casefold()
    if outcome in {"active", "confirmed_active"}:
        return "active"
    if outcome in {"inactive", "confirmed_inactive"}:
        return "inactive"
    if attempt.http_status in {404, 410} and bool(
        (context or {}).get("listing_specific_404")
    ):
        return "inactive"
    return "unknown"


def assess_application_destination(
    *,
    job_url: str,
    attempts: Sequence[URLAttempt | Mapping[str, Any]],
) -> str:
    if not job_url:
        return "not_provided"

    by_dimension = _attempt_map(attempts)
    attempt = by_dimension.get("application_destination")
    if attempt is None or not attempt.attempted:
        return "not_checked"

    outcome = attempt.outcome.casefold()
    if outcome in {"verified_accepting", "accepting", "confirmed_accepting"}:
        return "verified_accepting"
    if outcome in {
        "not_accepting",
        "not_accepting_or_closed",
        "closed",
    }:
        return "not_accepting_or_closed"
    if attempt.blocked_reason or attempt.error_category == "blocked_or_challenged":
        return "unreachable_or_blocked"
    if attempt.http_status is not None:
        if 200 <= attempt.http_status < 400:
            # Reaching a page is not proof that applications are accepted.
            return "unknown"
        if attempt.http_status in {404, 410}:
            return "not_accepting_or_closed"
        return "unreachable_or_blocked"
    if attempt.error_category:
        return "unreachable_or_blocked"
    return "unknown"


def build_url_verification(
    opportunity: Mapping[str, Any],
    attempts: Sequence[URLAttempt | Mapping[str, Any]],
    *,
    omission_recorded: bool = False,
    checked_at: str = "",
) -> URLVerification:
    if not isinstance(opportunity, Mapping):
        raise VerificationError("opportunity must be an object")

    job_url = str(opportunity.get("canonical_url") or opportunity.get("job_url") or "")
    normalized_attempts = [
        _coerce_attempt(item, index) for index, item in enumerate(attempts)
    ]

    return URLVerification(
        opportunity_id=str(opportunity.get("opportunity_id", "")),
        job_url=job_url,
        accessibility=assess_accessibility(
            job_url=job_url, attempts=normalized_attempts
        ),
        listing_activity=assess_listing_activity(
            job_url=job_url, attempts=normalized_attempts, context=opportunity
        ),
        application_destination=assess_application_destination(
            job_url=job_url, attempts=normalized_attempts
        ),
        attempts=normalized_attempts,
        omission_recorded=bool(omission_recorded),
        checked_at=checked_at,
    )


def verification_required(opportunity: Mapping[str, Any]) -> bool:
    """Return whether URL verification is mandatory for this opportunity.

    The frozen plan requires verification for required URLs per Retain. The
    caller supplies the opportunity's required/optional marker when one exists.
    Without that marker, a Retain with a URL is treated as required; a
    missing URL is a terminal recorded limitation, not an endless task.
    """

    if not str(opportunity.get("canonical_url") or opportunity.get("job_url") or ""):
        return False
    return bool(opportunity.get("verification_required", True))


def research_triggers(
    opportunity: Mapping[str, Any],
    evaluation: Mapping[str, Any] | None = None,
) -> list[str]:
    """Return material research triggers without researching indiscriminately."""

    triggers: list[str] = []
    evaluation = evaluation or {}

    overall = str(evaluation.get("overall_suitability") or "")
    technical = str(evaluation.get("technical_alignment") or "")
    experience = str(evaluation.get("experience_eligibility") or "")
    flexibility = str(evaluation.get("experience_flexibility") or "")

    if overall in {"Weak Match", "Insufficient Evidence"}:
        triggers.append("weak_or_insufficient_assessment")
    if technical == "Weak" or experience == "Weak":
        triggers.append("experience_or_technical_gap")
    if flexibility == "Not Established":
        triggers.append("unclear_flexibility")
    if str(evaluation.get("employer_attribution") or "") == "Unknown":
        triggers.append("unclear_employer_attribution")
    if str(opportunity.get("work_mode") or "").casefold() in {
        "uncertain",
        "unknown",
        "",
    }:
        triggers.append("location_or_remote_uncertainty")
    if str(opportunity.get("description") or "").strip() == "":
        triggers.append("missing_description")
    if bool(evaluation.get("mandatory_barrier")):
        triggers.append("ambiguous_or_mandatory_requirement")

    # Deduplicate while preserving order.
    return list(dict.fromkeys(triggers))


def research_required(
    opportunity: Mapping[str, Any],
    evaluation: Mapping[str, Any] | None = None,
) -> bool:
    return bool(research_triggers(opportunity, evaluation))


def employer_flexibility_evidence_valid(value: str) -> bool:
    return value in EMPLOYER_FLEXIBILITY_VALUES


def experience_alternatives_evidence_valid(value: str) -> bool:
    return value in EXPERIENCE_ALTERNATIVES_VALUES
