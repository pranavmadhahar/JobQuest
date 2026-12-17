from __future__ import annotations

from datetime import datetime, timezone

from scripts.llm_retry import retry_delay_seconds


NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)


def test_retry_after_delta_seconds_takes_precedence_over_reset_fields() -> None:
    delay = retry_delay_seconds(
        {"Retry-After": "60", "X-RateLimit-Reset-Requests": "2s"},
        {"error": {"retry_after": 3}},
        now=NOW,
    )
    assert delay == 60


def test_retry_after_http_date_is_parsed_relative_to_supplied_now() -> None:
    delay = retry_delay_seconds(
        {"retry-after": "Thu, 17 Dec 2026 12:01:00 GMT"},
        {},
        now=NOW,
    )
    assert delay == 60


def test_reset_fields_choose_the_latest_required_window() -> None:
    delay = retry_delay_seconds(
        {
            "X-RateLimit-Reset-Requests": "2s",
            "x-ratelimit-reset-tokens": "1m",
        },
        {},
        now=NOW,
    )
    assert delay == 60


def test_reset_epoch_and_body_metadata_are_supported() -> None:
    epoch = NOW.timestamp()
    delay = retry_delay_seconds(
        {"RateLimit-Reset": str(epoch + 45)},
        {},
        now=NOW,
    )
    assert delay == 45

    assert retry_delay_seconds({}, {"error": {"resets_in_seconds": 30}}, now=NOW) == 30


def test_unusable_retry_metadata_returns_none() -> None:
    assert retry_delay_seconds({"Retry-After": "tomorrow"}, {"error": "busy"}, now=NOW) is None
