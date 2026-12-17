"""Reset-delay parsing for durable, deferred LLM attempts."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Mapping

_DURATION_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?)?\s*$",
    re.IGNORECASE,
)
_RESET_HEADERS = (
    "ratelimit-reset",
    "x-ratelimit-reset",
    "x-ratelimit-reset-requests",
    "x-ratelimit-reset-tokens",
)
_RETRY_BODY_KEYS = ("retry_after", "retry_after_seconds", "retry_after_ms")
_RESET_BODY_KEYS = ("reset_in_seconds", "resets_in_seconds", "reset_after_seconds")
_RESET_AT_BODY_KEYS = ("reset_at", "reset_time", "window_reset_at")


def _aware_now(now: datetime | None) -> datetime:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _parse_http_date(value: str, now: datetime) -> float | None:
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, (parsed.astimezone(timezone.utc) - now).total_seconds())


def _parse_delta(value: Any, now: datetime, *, epoch_allowed: bool) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number < 0:
            return None
        if epoch_allowed and number >= 1_000_000_000:
            return max(0.0, number - now.timestamp())
        return number

    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        match = _DURATION_RE.fullmatch(text)
        if match:
            number = float(match.group(1))
            unit = (match.group(2) or "s").lower()
            if unit.startswith("ms") or unit.startswith("millisecond"):
                return number / 1000.0
            if unit.startswith("m"):
                return number * 60.0
            if unit.startswith("h"):
                return number * 3600.0
            if unit.startswith("d"):
                return number * 86400.0
            return number
        return _parse_http_date(text, now)
    if number < 0:
        return None
    if epoch_allowed and number >= 1_000_000_000:
        return max(0.0, number - now.timestamp())
    return number


def _body_mapping(body: Any) -> Mapping[str, Any]:
    if isinstance(body, Mapping):
        return body
    if isinstance(body, str):
        try:
            value = json.loads(body)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, Mapping) else {}
    return {}


def _nested_values(body: Mapping[str, Any]):
    pending: list[Mapping[str, Any]] = [body]
    while pending:
        current = pending.pop()
        yield current
        for key in ("error", "details", "metadata", "rate_limit"):
            nested = current.get(key)
            if isinstance(nested, Mapping):
                pending.append(nested)


def retry_delay_seconds(
    headers: Mapping[str, Any] | None,
    body: Any,
    *,
    now: datetime | None = None,
) -> float | None:
    """Return the provider's declared cooldown, preferring Retry-After.

    Numeric Retry-After values are delta-seconds; HTTP-date values are converted
    to a delay. Reset headers accept delta seconds, duration strings, or epoch
    timestamps. When separate request/token windows are present, wait for the
    latest of them. Structured error-body reset fields are the final fallback.
    """

    current = _aware_now(now)
    normalized_headers = {
        str(key).strip().lower(): value
        for key, value in (headers or {}).items()
    }

    retry_after = normalized_headers.get("retry-after")
    if retry_after is not None:
        delay = _parse_delta(retry_after, current, epoch_allowed=False)
        if delay is not None:
            return delay

    reset_delays = [
        delay
        for key in _RESET_HEADERS
        if (value := normalized_headers.get(key)) is not None
        if (delay := _parse_delta(value, current, epoch_allowed=True)) is not None
    ]
    if reset_delays:
        return max(reset_delays)

    structured = _body_mapping(body)
    for item in _nested_values(structured):
        for key in _RETRY_BODY_KEYS:
            if key in item:
                scale = 0.001 if key.endswith("_ms") else 1.0
                delay = _parse_delta(item[key], current, epoch_allowed=False)
                if delay is not None:
                    return delay * scale
        for key in _RESET_BODY_KEYS:
            if key in item:
                delay = _parse_delta(item[key], current, epoch_allowed=False)
                if delay is not None:
                    return delay
        for key in _RESET_AT_BODY_KEYS:
            if key in item:
                delay = _parse_delta(item[key], current, epoch_allowed=True)
                if delay is not None:
                    return delay
    return None
