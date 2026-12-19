
"""Persistent provider quota tracking.

Uses function-based operations, UTC daily limits, file locking,
and atomic state-file updates.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import tempfile

from datetime import datetime, timezone
from pathlib import Path
from typing import Callable


DEFAULT_STATE_PATH = Path("config/local/provider-usage.json")


def get_utc_date(clock: Callable | None = None) -> str:
    """Return the current UTC date."""

    now = clock() if clock else datetime.now(timezone.utc)

    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("Clock must return a timezone-aware datetime")

    return now.astimezone(timezone.utc).date().isoformat()


def fingerprint_secret(secret: str) -> str:
    """Return a non-reversible identifier for a provider credential."""

    if not isinstance(secret, str) or not secret:
        raise ValueError("Secret must be a non-empty string")

    return hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16]


def read_usage_state(state_path: Path) -> dict:
    """Read and validate the persistent usage state."""

    if not isinstance(state_path, Path):
        state_path = Path(state_path)

    if not state_path.exists():
        return {
            "version": 1,
            "providers": {},
        }

    try:
        with state_path.open("r", encoding="utf-8") as file:
            state = json.load(file)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("Unable to read provider quota state") from exc

    if (
        not isinstance(state, dict)
        or state.get("version") != 1
        or not isinstance(state.get("providers"), dict)
    ):
        raise RuntimeError("Invalid provider quota state structure")

    return state


def write_usage_state(state_path: Path, state: dict) -> None:
    """Write usage state atomically with restrictive file permissions."""

    state_path = Path(state_path)
    state_path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = None
    file_descriptor = None

    try:
        file_descriptor, temp_name = tempfile.mkstemp(
            prefix=f".{state_path.name}.",
            suffix=".tmp",
            dir=state_path.parent,
        )
        temp_path = Path(temp_name)

        os.fchmod(file_descriptor, 0o600)

        with os.fdopen(
            file_descriptor,
            "w",
            encoding="utf-8",
        ) as file:
            file_descriptor = None

            json.dump(state, file, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())

        os.replace(temp_path, state_path)
        temp_path = None

    except (OSError, TypeError, ValueError) as exc:
        raise RuntimeError("Unable to persist provider quota state") from exc

    finally:
        if file_descriptor is not None:
            os.close(file_descriptor)

        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def reserve_quota(
    *,
    provider: str,
    scope: str,
    daily_limit: int,
    state_path: str | Path = DEFAULT_STATE_PATH,
    clock: Callable | None = None,
) -> dict:
    """Reserve one request against a provider's daily quota.

    Reservations are persisted before the external request. Consequently,
    interrupted requests and timeouts still consume a reservation.
    """

    if not isinstance(provider, str) or not provider.strip():
        raise ValueError("Provider must be a non-empty string")

    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("Scope must be a non-empty string")

    if (
        not isinstance(daily_limit, int)
        or isinstance(daily_limit, bool)
        or daily_limit < 1
    ):
        raise ValueError("daily_limit must be a positive integer")

    state_path = Path(state_path)
    lock_path = state_path.with_suffix(state_path.suffix + ".lock")

    today = get_utc_date(clock)

    provider_key = f"{provider.strip()}:{scope.strip()}"

    state_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with lock_path.open("a", encoding="utf-8") as lock_file:
            os.chmod(lock_path, 0o600)
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)

            state = read_usage_state(state_path)
            providers = state["providers"]

            entry = providers.get(provider_key)

            if entry is None:
                entry = {
                    "date": today,
                    "used": 0,
                }

            if not isinstance(entry, dict):
                raise RuntimeError("Invalid provider quota entry")

            recorded_date = entry.get("date")
            used = entry.get("used")

            if (
                not isinstance(recorded_date, str)
                or not isinstance(used, int)
                or isinstance(used, bool)
                or used < 0
            ):
                raise RuntimeError("Invalid provider quota usage")

            if recorded_date > today:
                raise RuntimeError("Provider quota state contains a future date")

            if recorded_date != today:
                used = 0

            if used >= daily_limit:
                raise RuntimeError(
                    f"Daily quota exhausted for provider '{provider}'"
                )

            used += 1

            providers[provider_key] = {
                "date": today,
                "used": used,
            }

            write_usage_state(state_path, state)

            return {
                "provider": provider,
                "date": today,
                "used": used,
                "limit": daily_limit,
                "remaining": daily_limit - used,
            }

    except RuntimeError:
        raise
    except OSError as exc:
        raise RuntimeError("Provider quota storage is unavailable") from exc
