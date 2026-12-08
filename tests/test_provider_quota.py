"""Tests for function-based provider quota management."""

import json
import tempfile

from datetime import datetime, timezone
from pathlib import Path

from scripts.provider_quota import (
    fingerprint_secret,
    reserve_quota,
)


def create_test_state():
    """Create an isolated temporary quota state for a test."""

    temp_dir = tempfile.TemporaryDirectory()
    state_path = Path(temp_dir.name) / "usage.json"

    current_time = datetime(
        2026, 12, 8, 10, 0, tzinfo=timezone.utc
    )

    return temp_dir, state_path, current_time


def reserve(state_path, current_time, limit=100):
    """Reserve one Jooble request using the test clock."""

    return reserve_quota(
        provider="jooble",
        scope="india-test-key",
        daily_limit=limit,
        state_path=state_path,
        clock=lambda: current_time,
    )


def test_first_reservation_starts_at_one():
    temp_dir, state_path, current_time = create_test_state()

    try:
        result = reserve(state_path, current_time)

        assert result["used"] == 1
        assert result["remaining"] == 99
        assert result["limit"] == 100

    finally:
        temp_dir.cleanup()


def test_usage_persists_between_function_calls():
    temp_dir, state_path, current_time = create_test_state()

    try:
        reserve(state_path, current_time)

        result = reserve(state_path, current_time)

        assert result["used"] == 2
        assert result["remaining"] == 98

    finally:
        temp_dir.cleanup()


def test_daily_limit_blocks_additional_reservations():
    temp_dir, state_path, current_time = create_test_state()

    try:
        for _ in range(3):
            reserve(state_path, current_time, limit=3)

        try:
            reserve(state_path, current_time, limit=3)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Expected daily quota exhaustion")

        state = json.loads(state_path.read_text())
        entry = state["providers"]["jooble:india-test-key"]

        assert entry["used"] == 3

    finally:
        temp_dir.cleanup()


def test_counter_resets_after_utc_date_changes():
    temp_dir, state_path, current_time = create_test_state()

    try:
        reserve(state_path, current_time)

        next_day = datetime(
            2026, 12, 9, 0, 0, tzinfo=timezone.utc
        )

        result = reserve(state_path, next_day)

        assert result["date"] == "2026-12-09"
        assert result["used"] == 1
        assert result["remaining"] == 99

    finally:
        temp_dir.cleanup()


def test_utc_date_is_used_regardless_of_local_offset():
    temp_dir, state_path, current_time = create_test_state()

    try:
        local_time = datetime.fromisoformat(
            "2026-12-09T01:00:00+05:30"
        )

        result = reserve(state_path, local_time)

        assert result["date"] == "2026-12-08"

    finally:
        temp_dir.cleanup()


def test_providers_and_scopes_are_tracked_separately():
    temp_dir, state_path, current_time = create_test_state()

    try:
        reserve_quota(
            provider="jooble",
            scope="key-a",
            daily_limit=100,
            state_path=state_path,
            clock=lambda: current_time,
        )

        reserve_quota(
            provider="jooble",
            scope="key-b",
            daily_limit=100,
            state_path=state_path,
            clock=lambda: current_time,
        )

        reserve_quota(
            provider="adzuna",
            scope="key-a",
            daily_limit=100,
            state_path=state_path,
            clock=lambda: current_time,
        )

        state = json.loads(state_path.read_text())

        assert len(state["providers"]) == 3

    finally:
        temp_dir.cleanup()


def test_corrupt_state_fails_closed():
    temp_dir, state_path, current_time = create_test_state()

    try:
        state_path.write_text("{invalid json")

        try:
            reserve(state_path, current_time)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Expected corrupt state to be rejected")

    finally:
        temp_dir.cleanup()


def test_invalid_state_structure_fails_closed():
    temp_dir, state_path, current_time = create_test_state()

    try:
        state_path.write_text(json.dumps({
            "version": 2,
            "providers": {},
        }))

        try:
            reserve(state_path, current_time)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Expected invalid state to be rejected")

    finally:
        temp_dir.cleanup()


def test_future_recorded_date_fails_closed():
    temp_dir, state_path, current_time = create_test_state()

    try:
        state_path.write_text(json.dumps({
            "version": 1,
            "providers": {
                "jooble:india-test-key": {
                    "date": "2026-12-10",
                    "used": 10,
                }
            },
        }))

        try:
            reserve(state_path, current_time)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Expected future date to be rejected")

    finally:
        temp_dir.cleanup()


def test_api_secret_fingerprint_does_not_reveal_secret():
    secret = "example-private-api-key"
    fingerprint = fingerprint_secret(secret)

    assert fingerprint != secret
    assert len(fingerprint) == 16


def test_invalid_daily_limit_is_rejected():
    temp_dir, state_path, current_time = create_test_state()

    try:
        for invalid_limit in (0, True):
            try:
                reserve(
                    state_path,
                    current_time,
                    limit=invalid_limit,
                )
            except ValueError:
                pass
            else:
                raise AssertionError(
                    f"Expected invalid limit rejection: {invalid_limit}"
                )

    finally:
        temp_dir.cleanup()
