"""Validated employer research and URL verification adapters.

The pipeline consumes structured evidence, not live fetches. These adapters
wrap an injected research source or URL-check source and normalize its result
into the existing pipeline contracts. No live network request is made unless
the caller supplies a source that performs one; offline tests use in-memory or
mocked sources.

Employer research evidence is recorded separately from the final assessment.
It feeds evaluation through the normal pipeline and must not be used as a
hidden ranking input. URL attempts keep the three independent statuses from
``scripts.verification`` and never collapse a blocked/inconclusive result
into a successful or negative one.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Mapping, Protocol, Sequence

from .verification import (
    EMPLOYER_FLEXIBILITY_VALUES,
    EXPERIENCE_ALTERNATIVES_VALUES,
    URLAttempt,
    URLVerification,
    VerificationError,
    build_url_verification,
    research_triggers,
)


class AdapterError(ValueError):
    """Base error for malformed or unavailable adapter evidence."""


class ResearchAdapterError(AdapterError):
    """Employer research evidence is missing, malformed or uncorrelated."""


class URLVerificationAdapterError(AdapterError):
    """URL verification evidence is missing, malformed or uncorrelated."""


class ResearchSource(Protocol):
    def research(self, opportunity: Mapping[str, Any]) -> Mapping[str, Any]:
        ...


class URLVerificationSource(Protocol):
    def verify(
        self,
        opportunity: Mapping[str, Any],
    ) -> Sequence[URLAttempt | Mapping[str, Any]]:
        ...


_RETRYABLE_EXCEPTIONS = (TimeoutError, ConnectionError, OSError)
_URL_ATTRIBUTION_VALUES = {
    "Direct employer",
    "Recruitment agency",
    "Job-board publisher",
    "End client",
    "Unknown",
}
_NO_EVIDENCE_MARKERS = (
    "no evidence",
    "no relevant",
    "not found",
    "unavailable",
    "could not be found",
)


def _source_call(
    source: Any,
    opportunity: Mapping[str, Any],
    method: str,
) -> Any:
    if callable(source) and not hasattr(source, method):
        return source(opportunity)
    function = getattr(source, method, None)
    if not callable(function):
        raise AdapterError(
            f"research/verification source must provide {method}() or be callable"
        )
    return function(opportunity)


def _invoke_with_retries(
    source: Any,
    opportunity: Mapping[str, Any],
    method: str,
    *,
    max_attempts: int,
    initial_delay: float,
    sleep: Callable[[float], None],
) -> Any:
    if max_attempts < 1:
        raise AdapterError("adapter max_attempts must be at least 1")
    if initial_delay < 0:
        raise AdapterError("adapter initial_delay must not be negative")

    delay = initial_delay
    for attempt in range(1, max_attempts + 1):
        try:
            return _source_call(source, opportunity, method)
        except _RETRYABLE_EXCEPTIONS as exc:
            if attempt >= max_attempts:
                raise
            sleep(delay)
            delay = min(30.0, delay * 2) if delay else 0.5


def _text(value: Any, label: str) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    raise AdapterError(f"{label} must be a string")


def _first_text(values: Sequence[Any], label: str) -> str:
    for value in values:
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _string_list(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        if not value.strip():
            return []
        return [value.strip()]
    if not isinstance(value, (list, tuple)):
        raise AdapterError(f"{label} must be a list or tuple")
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise AdapterError(f"{label}[{index}] must be a non-empty string")
        result.append(item.strip())
    return result


def _source_list(
    value: Any,
    label: str,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Normalize source URLs and retain source metadata for persistence."""

    if value is None:
        return [], []
    if isinstance(value, str):
        value = [value]
    elif not isinstance(value, (list, tuple)):
        raise AdapterError(f"{label} must be a list or tuple")

    urls: list[str] = []
    details: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if isinstance(item, str):
            url = item.strip()
            if not url.startswith(("https://", "http://")):
                raise AdapterError(
                    f"{label}[{index}] must be an http(s) URL or source object"
                )
            urls.append(url)
            details.append({"url": url, "source_type": "unknown"})
            continue
        if not isinstance(item, Mapping):
            raise AdapterError(f"{label}[{index}] must be a string or object")
        url = _first_text(
            [item.get("url"), item.get("source_url"), item.get("link")],
            f"{label}[{index}].url",
        )
        if not url.startswith(("https://", "http://")):
            raise AdapterError(
                f"{label}[{index}] must include an http(s) URL"
            )
        urls.append(url)
        details.append(
            {
                "url": url,
                "title": _first_text(
                    [item.get("title"), item.get("name")],
                    f"{label}[{index}].title",
                ),
                "source_type": _first_text(
                    [item.get("source_type"), item.get("type")],
                    f"{label}[{index}].source_type",
                )
                or "unknown",
            }
        )
    return urls, details


def _validate_opportunity_correlation(
    value: Mapping[str, Any],
    opportunity: Mapping[str, Any],
    label: str,
) -> None:
    candidate = value.get("opportunity_id")
    if candidate is None:
        nested = value.get("opportunity")
        if isinstance(nested, Mapping):
            candidate = nested.get("opportunity_id")
    if candidate is not None and str(candidate) != str(opportunity["opportunity_id"]):
        raise AdapterError(
            f"{label} opportunity_id {candidate!r} does not match "
            f"{opportunity['opportunity_id']!r}"
        )


def _normalize_research_record(
    raw: Mapping[str, Any],
    opportunity: Mapping[str, Any],
    triggers: Sequence[str],
) -> dict[str, Any]:
    try:
        _validate_opportunity_correlation(raw, opportunity, "research evidence")
    except AdapterError as exc:
        raise ResearchAdapterError(str(exc)) from exc

    findings = raw.get("findings")
    if findings is None:
        findings = raw
    if not isinstance(findings, Mapping):
        raise ResearchAdapterError("research findings must be an object")

    summary = _first_text(
        [
            findings.get("summary"),
            findings.get("summary_text"),
            raw.get("summary"),
            raw.get("company_research"),
        ],
        "research summary",
    )
    if not summary:
        raise ResearchAdapterError("research evidence must include a summary")

    sources, source_details = _source_list(
        findings.get("sources")
        or findings.get("source_urls")
        or raw.get("sources")
        or raw.get("source_urls"),
        "research sources",
    )
    if not sources and not any(
        marker in summary.casefold() for marker in _NO_EVIDENCE_MARKERS
    ):
        raise ResearchAdapterError(
            "research evidence must include sources or explicitly report "
            "that no evidence was found"
        )

    limitations = _string_list(
        findings.get("limitations") or raw.get("limitations"),
        "research limitations",
    )
    if not sources:
        limitations.append("No employer research sources were available.")
    if not any(
        "flexibility" in limitation.casefold() for limitation in limitations
    ):
        flexibility_raw = (
            findings.get("employer_flexibility_evidence")
            or raw.get("employer_flexibility_evidence")
        )
        if not flexibility_raw:
            limitations.append(
                "Employer flexibility was not established by the research."
            )

    flexibility = _first_text(
        [
            findings.get("employer_flexibility_evidence"),
            raw.get("employer_flexibility_evidence"),
        ],
        "employer flexibility evidence",
    ) or "Unclear"
    if flexibility not in EMPLOYER_FLEXIBILITY_VALUES:
        raise ResearchAdapterError(
            "invalid employer_flexibility_evidence: "
            f"{flexibility!r}; expected one of "
            f"{sorted(EMPLOYER_FLEXIBILITY_VALUES)}"
        )

    alternatives = _first_text(
        [
            findings.get("experience_alternatives_evidence"),
            raw.get("experience_alternatives_evidence"),
        ],
        "experience alternatives evidence",
    ) or "Unclear"
    if alternatives not in EXPERIENCE_ALTERNATIVES_VALUES:
        raise ResearchAdapterError(
            "invalid experience_alternatives_evidence: "
            f"{alternatives!r}; expected one of "
            f"{sorted(EXPERIENCE_ALTERNATIVES_VALUES)}"
        )

    attribution = _first_text(
        [
            findings.get("employer_attribution"),
            raw.get("employer_attribution"),
        ],
        "employer attribution",
    ) or "Unknown"
    if attribution not in _URL_ATTRIBUTION_VALUES:
        raise ResearchAdapterError(
            "invalid employer_attribution: "
            f"{attribution!r}; expected one of "
            f"{sorted(_URL_ATTRIBUTION_VALUES)}"
        )

    employer = _first_text(
        [
            findings.get("employer"),
            raw.get("employer"),
            raw.get("company"),
        ],
        "research employer",
    ) or "Unknown"
    website = _first_text(
        [findings.get("company_website"), raw.get("company_website")],
        "company website",
    )
    if website and not website.startswith(("https://", "http://")):
        raise ResearchAdapterError("company_website must be an http(s) URL")

    website_reviewed = raw.get("website_reviewed")
    if not isinstance(website_reviewed, bool):
        website_reviewed = bool(website)

    job_description_available = raw.get("job_description_available")
    if not isinstance(job_description_available, bool):
        job_description_available = bool(
            findings.get("job_description_available")
        )
    if not job_description_available:
        limitations.append("No actual job description was available from research.")

    contrary = bool(raw.get("contrary"))
    if flexibility == "Contrary":
        contrary = True

    role_information = _first_text(
        [
            findings.get("role_information"),
            raw.get("role_information"),
        ],
        "role information",
    )

    return {
        "opportunity_id": str(opportunity["opportunity_id"]),
        "trigger": "; ".join(triggers),
        "status": "completed",
        "findings": {
            "summary": summary,
            "sources": sources,
            "source_urls": sources,
            "source_details": source_details,
            "limitations": limitations,
            "role_information": role_information,
            "job_description_available": job_description_available,
        },
        "sources": sources,
        "source_urls": sources,
        "source_details": source_details,
        "employer": employer,
        "employer_attribution": attribution,
        "company_website": website,
        "website_reviewed": website_reviewed,
        "role_information": role_information,
        "job_description_available": job_description_available,
        "employer_flexibility_evidence": flexibility,
        "experience_alternatives_evidence": alternatives,
        "contrary": contrary,
        "limitations": limitations,
        "triggered": list(triggers),
    }


def build_research_evidence(
    opportunity: Mapping[str, Any],
    source: Any,
    *,
    triggers: Sequence[str] | None = None,
    max_attempts: int = 3,
    initial_delay: float = 0.5,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run an injected research source and return a validated research record.

    An empty mapping is returned when no research trigger applies. Transient
    transport/provider errors are retried with bounded backoff; malformed or
    uncorrelated evidence fails closed without retry.
    """

    active_triggers = (
        list(triggers)
        if triggers is not None
        else research_triggers(opportunity)
    )
    if not active_triggers:
        return {}

    raw = _invoke_with_retries(
        source,
        opportunity,
        "research",
        max_attempts=max_attempts,
        initial_delay=initial_delay,
        sleep=sleep,
    )
    if raw is None:
        raise ResearchAdapterError("employer research source returned no evidence")
    if not isinstance(raw, Mapping):
        raise ResearchAdapterError("employer research evidence must be an object")
    return _normalize_research_record(raw, opportunity, active_triggers)


class EmployerResearchAdapter:
    """Callable adapter adapting a research source to the pipeline contract."""

    def __init__(
        self,
        source: Any,
        *,
        max_attempts: int = 3,
        initial_delay: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.source = source
        self.max_attempts = max_attempts
        self.initial_delay = initial_delay
        self.sleep = sleep

    def __call__(self, opportunity: Mapping[str, Any]) -> dict[str, Any]:
        return build_research_evidence(
            opportunity,
            self.source,
            max_attempts=self.max_attempts,
            initial_delay=self.initial_delay,
            sleep=self.sleep,
        )


def build_research_adapter(
    source: Any,
    **kwargs: Any,
) -> EmployerResearchAdapter:
    """Build a research adapter from a source object or callable."""

    return EmployerResearchAdapter(source, **kwargs)


def _attempt_correlation(
    item: Mapping[str, Any],
    opportunity: Mapping[str, Any],
    index: int,
) -> None:
    try:
        _validate_opportunity_correlation(
            item,
            opportunity,
            f"verification attempt {index}",
        )
    except AdapterError as exc:
        raise URLVerificationAdapterError(str(exc)) from exc


def _normalize_url_attempts(
    raw: Any,
    opportunity: Mapping[str, Any],
) -> list[URLAttempt | Mapping[str, Any]]:
    if isinstance(raw, URLVerification):
        _validate_opportunity_correlation(
            {"opportunity_id": raw.opportunity_id},
            opportunity,
            "verification result",
        )
        return list(raw.attempts)
    if isinstance(raw, URLAttempt):
        raw = [raw]
    elif isinstance(raw, Mapping) and "attempts" in raw:
        try:
            _validate_opportunity_correlation(
                raw,
                opportunity,
                "verification evidence",
            )
        except AdapterError as exc:
            raise URLVerificationAdapterError(str(exc)) from exc
        raw = raw["attempts"]
    elif isinstance(raw, Mapping) and "dimension" in raw:
        raw = [raw]
    elif (
        not isinstance(raw, Mapping)
        and not isinstance(raw, (list, tuple))
        and hasattr(raw, "attempts")
    ):
        raw = list(raw.attempts)

    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise URLVerificationAdapterError(
            "verification evidence must be a list of URL attempts or an object "
            "with an attempts array"
        )

    seen: set[str] = set()
    normalized: list[URLAttempt | Mapping[str, Any]] = []
    for index, item in enumerate(raw):
        if isinstance(item, Mapping):
            _attempt_correlation(item, opportunity, index)
            dimension = str(item.get("dimension") or "").strip()
            if not dimension:
                raise URLVerificationAdapterError(
                    f"verification attempt {index} has no dimension"
                )
            if dimension not in {
                "accessibility",
                "listing_activity",
                "application_destination",
            }:
                raise URLVerificationAdapterError(
                    f"verification attempt {index} has invalid dimension "
                    f"{dimension!r}"
                )
            if dimension in seen:
                raise URLVerificationAdapterError(
                    f"duplicate verification attempt for dimension {dimension!r}"
                )
            seen.add(dimension)
        normalized.append(item)
    return normalized


def build_url_verification_attempts(
    opportunity: Mapping[str, Any],
    source: Any,
    *,
    max_attempts: int = 3,
    initial_delay: float = 0.5,
    sleep: Callable[[float], None] = time.sleep,
) -> list[URLAttempt | Mapping[str, Any]]:
    """Run an injected URL source and return validated attempts.

    A missing URL yields no attempts, which the pipeline records as an optional
    omission or a mandatory pending item depending on workflow policy. A
    supplied result without a URL is treated as malformed evidence.
    """

    job_url = str(
        opportunity.get("canonical_url") or opportunity.get("job_url") or ""
    )
    raw = _invoke_with_retries(
        source,
        opportunity,
        "verify",
        max_attempts=max_attempts,
        initial_delay=initial_delay,
        sleep=sleep,
    )
    attempts = _normalize_url_attempts(raw, opportunity)
    if not job_url and attempts:
        raise URLVerificationAdapterError(
            "verification evidence was supplied without a job URL"
        )
    try:
        verification = build_url_verification(opportunity, attempts)
    except VerificationError as exc:
        raise URLVerificationAdapterError(str(exc)) from exc
    return list(verification.attempts)


class URLVerificationAdapter:
    """Callable adapter adapting a URL source to the pipeline contract."""

    def __init__(
        self,
        source: Any,
        *,
        max_attempts: int = 3,
        initial_delay: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.source = source
        self.max_attempts = max_attempts
        self.initial_delay = initial_delay
        self.sleep = sleep

    def __call__(
        self,
        opportunity: Mapping[str, Any],
    ) -> list[URLAttempt | Mapping[str, Any]]:
        return build_url_verification_attempts(
            opportunity,
            self.source,
            max_attempts=self.max_attempts,
            initial_delay=self.initial_delay,
            sleep=self.sleep,
        )


def build_url_verification_adapter(
    source: Any,
    **kwargs: Any,
) -> URLVerificationAdapter:
    """Build a URL verification adapter from a source object or callable."""

    return URLVerificationAdapter(source, **kwargs)


# Backwards-friendly short name for callers that treat both adapters uniformly.
build_verification_adapter = build_url_verification_adapter
