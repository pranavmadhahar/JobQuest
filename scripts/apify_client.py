"""Shared Apify API client.

Provides Actor execution, run-status retrieval, and dataset retrieval.

Network transport is explicitly injected. Actor execution is subject
to a local daily run quota. No automatic retries or polling.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

try:
    from .provider_http import (
        build_auth_headers,
        request_json,
        urllib_transport as shared_urllib_transport,
    )
except ImportError:
    from provider_http import (
        build_auth_headers,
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


DEFAULT_BASE_URL = "https://api.apify.com/v2"
DEFAULT_TIMEOUT = 30
DEFAULT_DAILY_RUN_LIMIT = 1


def get_capabilities() -> dict:
    """Return the operations supported by the shared Apify client."""

    return {
        "operations": [
            "start_actor_run",
            "get_actor_run",
            "get_dataset_items",
        ],
        "transport_injection_required": True,
        "automatic_retries": False,
        "automatic_polling": False,
        "quota_tracking": True,
    }


def validate_identifier(
    value: Any,
    field_name: str,
) -> None:
    """Validate an Apify identifier used in an API path."""

    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or value in {".", ".."}
        or len(value) > 128
        or any(char in value for char in ("/", "?", "#", "\\"))
    ):
        raise ValueError(f"Invalid {field_name}")


def validate_common(
    *,
    token: str | None,
    transport: Callable | None,
    base_url: str,
    timeout: int,
) -> None:
    """Validate shared API request configuration."""

    if not isinstance(token, str) or not token.strip():
        raise ValueError("Apify API token is not configured")

    if not callable(transport):
        raise ValueError("An explicit HTTP transport is required")

    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("base_url must be a non-empty string")

    parsed_url = urlsplit(base_url)

    if (
        parsed_url.scheme != "https"
        or not parsed_url.netloc
        or parsed_url.username is not None
        or parsed_url.password is not None
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise ValueError("base_url must be a valid HTTPS URL")

    if (
        not isinstance(timeout, int)
        or isinstance(timeout, bool)
        or timeout < 1
    ):
        raise ValueError("timeout must be a positive integer")


def urllib_transport(
    url: str,
    payload: dict,
    timeout: int,
    *,
    method: str = "GET",
    headers: dict | None = None,
) -> tuple[int, dict, bytes]:
    """Delegate to the shared urllib transport."""

    return shared_urllib_transport(
        url,
        payload,
        timeout,
        method=method,
        headers=headers,
    )


def build_api_url(
    path: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
) -> str:
    """Build an Apify API URL."""

    if not isinstance(path, str) or not path.startswith("/"):
        raise ValueError("API path must start with '/'")

    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("base_url must be a non-empty string")

    parsed_url = urlsplit(base_url)

    if (
        parsed_url.scheme != "https"
        or not parsed_url.netloc
        or parsed_url.username is not None
        or parsed_url.password is not None
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise ValueError("base_url must be a valid HTTPS URL")

    return f"{base_url.rstrip('/')}{path}"


def build_blocked_result(
    category: str,
    message: str,
) -> dict:
    """Return a standard result when a request is blocked locally."""

    return {
        "ok": False,
        "status": None,
        "data": None,
        "headers": {},
        "error": {
            "category": category,
            "message": message,
            "retryable": False,
            "provider_status": None,
        },
    }



def execute_api_request(
    *,
    url: str,
    payload: dict | None,
    token: str,
    transport: Callable,
    method: str = "GET",
    timeout: int = DEFAULT_TIMEOUT,
    success_statuses: tuple = (200,),
) -> dict:
    """Execute one authenticated Apify API request."""

    if method not in {"GET", "POST"}:
        raise ValueError("Unsupported HTTP method")

    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")

    headers = build_auth_headers(
        token,
        mode="bearer",
    )

    return request_json(
        url=url,
        payload=payload,
        transport=transport,
        timeout=timeout,
        method=method,
        headers=headers,
        success_statuses=success_statuses,
    )



def start_actor_run(
    *,
    actor_id: str,
    actor_input: dict,
    token: str,
    transport: Callable | None,
    daily_run_limit: int = DEFAULT_DAILY_RUN_LIMIT,
    base_url: str = DEFAULT_BASE_URL,
    timeout: int = DEFAULT_TIMEOUT,
    quota_state_path: str | Path = DEFAULT_STATE_PATH,
) -> dict:
    """Start one Actor run subject to the local daily run quota."""

    if not isinstance(actor_input, dict):
        return build_blocked_result(
            "invalid_request",
            "actor_input must be an object",
        )

    if (
        not isinstance(daily_run_limit, int)
        or isinstance(daily_run_limit, bool)
        or daily_run_limit < 1
    ):
        return build_blocked_result(
            "configuration_error",
            "daily_run_limit must be a positive integer",
        )

    try:
        validate_identifier(actor_id, "actor_id")

        validate_common(
            token=token,
            transport=transport,
            base_url=base_url,
            timeout=timeout,
        )

    except ValueError as exc:
        return build_blocked_result(
            "configuration_error",
            str(exc),
        )

    if not callable(transport):
        return build_blocked_result(
            "configuration_error",
            "An explicit HTTP transport is required",
        )

    credential_scope = fingerprint_secret(token)

    # Reserve the run quota before sending the execution request.
    try:
        quota_usage = reserve_quota(
            provider="apify",
            scope=credential_scope,
            daily_limit=daily_run_limit,
            state_path=quota_state_path,
        )
    except RuntimeError:
        return build_blocked_result(
            "resource_exhausted",
            "Apify run quota is exhausted or its state "
            "is unavailable; execution blocked",
        )

    encoded_actor_id = quote(actor_id, safe="~")

    url = build_api_url(
        f"/acts/{encoded_actor_id}/runs",
        base_url=base_url,
    )

    result = execute_api_request(
        url=url,
        payload=actor_input,
        token=token,
        transport=transport,
        method="POST",
        timeout=timeout,
        success_statuses=(200, 201),
    )

    result["quota_usage"] = quota_usage

    return result


def get_actor_run(
    *,
    run_id: str,
    token: str | None,
    transport: Callable | None,
    base_url: str = DEFAULT_BASE_URL,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """Retrieve one Actor run's status and metadata."""

    try:
        validate_identifier(run_id, "run_id")

        validate_common(
            token=token,
            transport=transport,
            base_url=base_url,
            timeout=timeout,
        )

    except ValueError as exc:
        return build_blocked_result(
            "configuration_error",
            str(exc),
        )

    if not isinstance(token, str) or not token.strip():
        return build_blocked_result(
            "configuration_error",
            "Apify API token is not configured",
        )
    if not callable(transport):
        return build_blocked_result(
            "configuration_error",
            "An explicit HTTP transport is required",
        )

    encoded_run_id = quote(run_id, safe="")

    url = build_api_url(
        f"/actor-runs/{encoded_run_id}",
        base_url=base_url,
    )

    return execute_api_request(
        url=url,
        payload={},
        token=token,
        transport=transport,
        method="GET",
        timeout=timeout,
    )


def get_dataset_items(
    *,
    dataset_id: str,
    token: str | None,
    transport: Callable | None,
    limit: int = 100,
    offset: int = 0,
    clean: bool = True,
    base_url: str = DEFAULT_BASE_URL,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """Retrieve one page of items from an Actor dataset."""

    try:
        validate_identifier(dataset_id, "dataset_id")

        validate_common(
            token=token,
            transport=transport,
            base_url=base_url,
            timeout=timeout,
        )

    except ValueError as exc:
        return build_blocked_result(
            "configuration_error",
            str(exc),
        )

    if not isinstance(token, str) or not token.strip():
        return build_blocked_result(
            "configuration_error",
            "Apify API token is not configured",
        )
    if not callable(transport):
        return build_blocked_result(
            "configuration_error",
            "An explicit HTTP transport is required",
        )

    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
    ):
        return build_blocked_result(
            "invalid_request",
            "limit must be a positive integer",
        )

    if (
        not isinstance(offset, int)
        or isinstance(offset, bool)
        or offset < 0
    ):
        return build_blocked_result(
            "invalid_request",
            "offset must be a non-negative integer",
        )

    if not isinstance(clean, bool):
        return build_blocked_result(
            "invalid_request",
            "clean must be a boolean",
        )

    encoded_dataset_id = quote(dataset_id, safe="")

    url = build_api_url(
        f"/datasets/{encoded_dataset_id}/items",
        base_url=base_url,
    )

    payload = {
        "format": "json",
        "clean": clean,
        "limit": limit,
        "offset": offset,
    }

    return execute_api_request(
        url=url,
        payload=payload,
        token=token,
        transport=transport,
        method="GET",
        timeout=timeout,
    )
