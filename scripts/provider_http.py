"""Shared HTTP utilities for JobQuest provider adapters."""

from __future__ import annotations

import json
import os
from typing import Callable

from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def get_secret(name: str, environ: dict | None = None) -> str:
    """Retrieve a required secret without exposing its value."""

    if not isinstance(name, str) or not name.strip():
        raise ValueError("Environment variable name is required")

    source = os.environ if environ is None else environ
    value = source.get(name)

    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Required credential {name} is not configured")

    return value.strip()


def build_auth_headers(
    api_key: str,
    *,
    mode: str = "bearer",
    header_name: str = "X-API-Key",
) -> dict:
    """Build standard API authentication headers."""

    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("API key must be a non-empty string")

    if mode == "bearer":
        return {"Authorization": f"Bearer {api_key}"}

    if mode == "api_key":
        if not isinstance(header_name, str) or not header_name.strip():
            raise ValueError("Authentication header name is required")

        return {header_name: api_key}

    raise ValueError(f"Unsupported authentication mode: {mode}")


def urllib_transport(
    url: str,
    payload: dict | None,
    timeout: int,
    *,
    method: str = "GET",
    headers: dict | None = None,
) -> tuple[int, dict, bytes]:
    """Execute one HTTP request using urllib."""

    if method not in {"GET", "POST"}:
        raise ValueError("Only GET and POST are supported")

    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1:
        raise ValueError("timeout must be a positive integer")

    request_headers = dict(headers or {})
    body = None

    if method == "GET" and payload:
        query = urlencode(payload, doseq=True)
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}{query}"

    elif method == "POST":
        body = json.dumps(payload or {}).encode("utf-8")
        request_headers.setdefault(
            "Content-Type",
            "application/json",
        )

    request = Request(
        url,
        data=body,
        headers=request_headers,
        method=method,
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            return (
                response.status,
                dict(response.headers),
                response.read(),
            )

    except HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()

    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise TimeoutError from exc

        raise ConnectionError from exc


def classify_http_status(status: int) -> dict:
    """Map an HTTP status to a provider-neutral error category."""

    if status == 401:
        category = "authentication_error"
        retryable = False
    elif status == 403:
        category = "access_denied"
        retryable = False
    elif status == 408:
        category = "timeout"
        retryable = True
    elif status == 429:
        category = "rate_limited"
        retryable = False
    elif status == 400:
        category = "invalid_request"
        retryable = False
    elif status >= 500:
        category = "provider_error"
        retryable = True
    else:
        category = "provider_error"
        retryable = False

    return {
        "category": category,
        "retryable": retryable,
        "provider_status": status,
    }


def request_json(
    *,
    url: str,
    payload: dict | None,
    timeout: int,
    transport: Callable[..., tuple[int, dict, bytes]],
    method: str = "GET",
    headers: dict | None = None,
    success_statuses: tuple = (200,),
) -> dict:
    """Execute one injected HTTP request and normalise its response.

    Automatic retries are deliberately excluded. The workflow owns
    retry decisions and must reserve quota for each new attempt.
    """

    if not callable(transport):
        raise ValueError("An explicit HTTP transport is required")

    try:
        status, response_headers, body = transport(
            url,
            payload,
            timeout,
            method=method,
            headers=headers or {},
        )

    except TimeoutError:
        return {
            "ok": False,
            "status": None,
            "data": None,
            "headers": {},
            "error": {
                "category": "timeout",
                "retryable": True,
                "provider_status": None,
            },
        }

    except (ConnectionError, OSError):
        return {
            "ok": False,
            "status": None,
            "data": None,
            "headers": {},
            "error": {
                "category": "network_error",
                "retryable": True,
                "provider_status": None,
            },
        }

    except Exception:
        return {
            "ok": False,
            "status": None,
            "data": None,
            "headers": {},
            "error": {
                "category": "network_error",
                "retryable": False,
                "provider_status": None,
            },
        }

    response_headers = dict(response_headers or {})

    if status not in success_statuses:
        error = classify_http_status(status)
        retry_after = response_headers.get("Retry-After")

        if retry_after and str(retry_after).isdigit():
            error["retry_after_seconds"] = int(retry_after)

        return {
            "ok": False,
            "status": status,
            "data": None,
            "headers": response_headers,
            "error": error,
        }

    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return {
            "ok": False,
            "status": status,
            "data": None,
            "headers": response_headers,
            "error": {
                "category": "response_error",
                "retryable": False,
                "provider_status": status,
            },
        }

    return {
        "ok": True,
        "status": status,
        "data": data,
        "headers": response_headers,
        "error": None,
    }
