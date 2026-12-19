
"""Jooble REST API adapter.

Function-based implementation.

Network transport is explicitly injected. This keeps tests offline and
prevents accidental live API calls during development.
"""

from __future__ import annotations

import os
import time

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

try:
    from .provider_http import (
        request_json,
        urllib_transport as shared_urllib_transport,
    )
except ImportError:
    from provider_http import (
        request_json,
        urllib_transport as shared_urllib_transport,
    )

try:
    from .provider_quota import (
        DEFAULT_STATE_PATH,
        fingerprint_secret,
        reserve_quota,
    )
except ImportError:
    from provider_quota import (
        DEFAULT_STATE_PATH,
        fingerprint_secret,
        reserve_quota,
    )


DEFAULT_PAGE_SIZE = 20
DEFAULT_TIMEOUT = 20
DEFAULT_BASE_URL = "https://in.jooble.org/api"
DEFAULT_DAILY_LIMIT = 100


def get_capabilities() -> dict:
    """Return the operations and constraints supported by Jooble."""

    return {
        "query_mode": "single",
        "location_mode": "single",
        "pagination": True,
        "continuation_mode": "page_token",
        "max_queries_per_request": 1,
        "max_locations_per_request": 1,
        "supported_actions": ["search", "continue"],
    }


def validate_task(
    task: dict,
    *,
    api_key: str | None,
    transport: Callable | None,
) -> None:
    """Validate a Jooble search task and its execution configuration."""

    if not isinstance(task, dict):
        raise ValueError("Task must be an object")

    if task.get("source_id") != "jooble":
        raise ValueError("Task source_id must be 'jooble'")

    if not isinstance(task.get("task_id"), str) or not task["task_id"]:
        raise ValueError("Task must contain a non-empty task_id")

    if task.get("action") not in {"search", "continue"}:
        raise NotImplementedError(
            "Jooble supports search and continue actions"
        )

    queries = task.get("queries")
    locations = task.get("locations")

    if (
        not isinstance(queries, list)
        or len(queries) != 1
        or not isinstance(queries[0], str)
        or not queries[0].strip()
    ):
        raise ValueError("Jooble requires exactly one non-empty query")

    if (
        not isinstance(locations, list)
        or len(locations) != 1
        or not isinstance(locations[0], str)
        or not locations[0].strip()
    ):
        raise ValueError("Jooble requires exactly one non-empty location")

    if task["action"] == "continue":
        parse_page_token(task.get("page_token"))

    if not isinstance(api_key, str) or not api_key.strip():
        raise RuntimeError("JOOBLE_API_KEY is not configured")

    if not callable(transport):
        raise RuntimeError(
            "No HTTP transport configured; live execution is disabled"
        )


def parse_page_token(token: Any) -> int:
    """Validate and convert a continuation page token."""

    if not isinstance(token, str) or not token.isdigit():
        raise ValueError(
            "Continuation task requires a numeric page_token"
        )

    page = int(token)

    if page < 2:
        raise ValueError(
            "Continuation page_token must be at least 2"
        )

    return page


def urllib_transport(
    url: str,
    payload: dict,
    timeout: int,
) -> tuple[int, dict, bytes]:
    """Perform one Jooble POST request using the shared HTTP transport."""

    return shared_urllib_transport(
        url,
        payload,
        timeout,
        method="POST",
        headers={"Content-Type": "application/json"},
    )


def empty_result(task: dict) -> dict:
    """Create an empty result using the common adapter contract."""

    return {
        "task_id": task.get("task_id"),
        "source_id": "jooble",
        "status": "failed",
        "records": [],
        "pagination": {
            "has_more": False,
            "next_page_token": None,
        },
        "usage": {
            "requests": 0,
            "compute_units": None,
            "estimated_cost": None,
            "currency": None,
            "duration_ms": None,
        },
        "metadata": {
            "retrieved_at": None,
            "provider_request_id": None,
            "partial_results": False,
            "completed_requests": 0,
            "retry_after_seconds": None,
            "quota_usage": None,
        },
        "error": None,
    }


def normalise_job(job: dict, retrieved_at: str) -> dict:
    """Convert a Jooble job into the common JobQuest job structure."""

    return {
        "source_id": "jooble",
        "source_job_id": (
            str(job["id"]) if job.get("id") is not None else None
        ),
        "title": job.get("title"),
        "company": job.get("company"),
        "description": job.get("snippet"),
        "original_url": job.get("link"),
        "location": job.get("location"),
        "work_arrangement": None,
        "employment_type": job.get("type"),
        "advertised_experience": None,
        "skills": None,
        "publication_date": job.get("updated"),
        "retrieved_at": retrieved_at,
        "provider_metadata": {
            "salary": job.get("salary"),
            "source": job.get("source"),
        },
    }


def build_error_result(
    result: dict,
    category: str,
    message: str,
    *,
    retryable: bool = False,
    provider_status: int | None = None,
    request_attempted: bool = False,
    duration_ms: int | None = None,
) -> dict:
    """Build a standard adapter error result."""

    result["status"] = (
        "blocked"
        if category in {
            "configuration_error",
            "invalid_request",
            "unsupported_operation",
            "resource_exhausted",
        }
        else "failed"
    )

    result["usage"]["requests"] = int(request_attempted)
    result["usage"]["duration_ms"] = duration_ms
    result["metadata"]["completed_requests"] = 0

    result["error"] = {
        "category": category,
        "message": message,
        "retryable": retryable,
        "provider_status": provider_status,
    }

    return result


def execute_task(
    task: dict,
    *,
    api_key: str | None = None,
    transport: Callable | None = None,
    base_url: str = DEFAULT_BASE_URL,
    page_size: int = DEFAULT_PAGE_SIZE,
    timeout: int = DEFAULT_TIMEOUT,
    daily_limit: int = DEFAULT_DAILY_LIMIT,
    quota_state_path: Path = DEFAULT_STATE_PATH,
) -> dict:
    """Execute exactly one Jooble API request for one planner task."""

    result = empty_result(task if isinstance(task, dict) else {})

    api_key = api_key or os.getenv("JOOBLE_API_KEY")

    # Validate adapter configuration.
    if (
        not isinstance(page_size, int)
        or isinstance(page_size, bool)
        or page_size < 1
    ):
        return build_error_result(
            result,
            "configuration_error",
            "page_size must be a positive integer",
        )

    if (
        not isinstance(timeout, int)
        or isinstance(timeout, bool)
        or timeout < 1
    ):
        return build_error_result(
            result,
            "configuration_error",
            "timeout must be a positive integer",
        )

    if (
        not isinstance(daily_limit, int)
        or isinstance(daily_limit, bool)
        or daily_limit < 1
    ):
        return build_error_result(
            result,
            "configuration_error",
            "daily_limit must be a positive integer",
        )

    if not isinstance(base_url, str) or not base_url.strip():
        return build_error_result(
            result,
            "configuration_error",
            "base_url must be a non-empty string",
        )

    # Validate task and execution requirements.
    try:
        validate_task(
            task,
            api_key=api_key,
            transport=transport,
        )

    except NotImplementedError as exc:
        return build_error_result(
            result,
            "unsupported_operation",
            str(exc),
        )

    except ValueError as exc:
        return build_error_result(
            result,
            "invalid_request",
            str(exc),
        )

    except RuntimeError as exc:
        return build_error_result(
            result,
            "configuration_error",
            str(exc),
        )

    if not isinstance(api_key, str) or not api_key.strip():
        return build_error_result(
            result,
            "configuration_error",
            "Jooble API key is not configured",
        )
    if not callable(transport):
        return build_error_result(
            result,
            "configuration_error",
            "An explicit HTTP transport is required",
        )

    page = (
        1
        if task["action"] == "search"
        else parse_page_token(task["page_token"])
    )

    payload = {
        "keywords": task["queries"][0].strip(),
        "location": task["locations"][0].strip(),
        "page": page,
        "ResultOnPage": page_size,
    }

    # The API key is part of the URL path. Never expose this URL.
    url = f"{base_url.rstrip('/')}/{quote(api_key, safe='')}"

    # Reserve quota before making the external request.
    try:
        quota_usage = reserve_quota(
            provider="jooble",
            scope=fingerprint_secret(api_key),
            daily_limit=daily_limit,
            state_path=quota_state_path,
        )

    except RuntimeError:
        return build_error_result(
            result,
            "resource_exhausted",
            "Jooble quota is exhausted or its state is unavailable; "
            "request blocked",
        )

    result["metadata"]["quota_usage"] = quota_usage

    # Execute one request through the shared HTTP foundation.
    started = time.monotonic()

    def invoke_transport(
        request_url,
        request_payload,
        request_timeout,
        **kwargs,
    ):
        # Preserve compatibility with existing three-argument transports.
        return transport(
            request_url,
            request_payload,
            request_timeout,
        )


    response = request_json(
        url=url,
        payload=payload,
        transport=invoke_transport,
        timeout=timeout,
        method="POST",
        headers={"Content-Type": "application/json"},
    )

    duration_ms = int((time.monotonic() - started) * 1000)

    status = response["status"]
    headers = response["headers"]

    result["usage"]["requests"] = int(status is not None)
    result["usage"]["duration_ms"] = duration_ms

    # Handle normalized HTTP and transport errors.
    if not response["ok"]:
        error = response["error"] or {}
        category = error.get("category", "provider_error")

        if status == 403:
            return build_error_result(
                result,
                "authentication_error",
                "Jooble rejected the API credentials",
                provider_status=status,
                request_attempted=True,
                duration_ms=duration_ms,
            )

        if status == 429:
            retry_after = headers.get("Retry-After")

            if retry_after and str(retry_after).isdigit():
                result["metadata"]["retry_after_seconds"] = int(retry_after)

            return build_error_result(
                result,
                "rate_limited",
                "Jooble daily request limit or rate limit reached",
                provider_status=status,
                request_attempted=True,
                duration_ms=duration_ms,
            )

        if status == 400:
            return build_error_result(
                result,
                "invalid_request",
                "Jooble rejected the search request",
                provider_status=status,
                request_attempted=True,
                duration_ms=duration_ms,
            )

        if status is None:
            if category == "timeout":
                return build_error_result(
                    result,
                    "timeout",
                    "Jooble request timed out",
                    retryable=True,
                    request_attempted=True,
                    duration_ms=duration_ms,
                )

            return build_error_result(
                result,
                "network_error",
                "Unable to connect to Jooble",
                retryable=True,
                request_attempted=True,
                duration_ms=duration_ms,
            )

        if category == "response_error":
            return build_error_result(
                result,
                "response_error",
                "Jooble returned invalid JSON",
                provider_status=status,
                request_attempted=True,
                duration_ms=duration_ms,
            )

        return build_error_result(
            result,
            "provider_error",
            f"Jooble returned HTTP status {status}",
            retryable=bool(error.get("retryable", False)),
            provider_status=status,
            request_attempted=True,
            duration_ms=duration_ms,
        )

    # Validate the decoded provider response.
    data = response["data"]

    if not isinstance(data, dict):
        return build_error_result(
            result,
            "response_error",
            "Jooble response must be a JSON object",
            provider_status=status,
            request_attempted=True,
            duration_ms=duration_ms,
        )

    jobs = data.get("jobs")
    total_count = data.get("totalCount")

    if (
        not isinstance(jobs, list)
        or not isinstance(total_count, int)
        or isinstance(total_count, bool)
        or total_count < 0
        or any(not isinstance(job, dict) for job in jobs)
    ):
        return build_error_result(
            result,
            "response_error",
            "Jooble response is missing valid totalCount or jobs",
            provider_status=status,
            request_attempted=True,
            duration_ms=duration_ms,
        )

    retrieved_at = datetime.now(timezone.utc).isoformat()

    result["records"] = [
        normalise_job(job, retrieved_at)
        for job in jobs
    ]

    has_more = page * page_size < total_count

    result["status"] = "completed"
    result["pagination"] = {
        "has_more": has_more,
        "next_page_token": str(page + 1) if has_more else None,
    }

    result["metadata"].update({
        "retrieved_at": retrieved_at,
        "partial_results": False,
        "completed_requests": 1,
    })

    return result
