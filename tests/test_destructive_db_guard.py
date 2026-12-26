"""Unit tests for the destructive-database fail-closed guard."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from destructive_db_guard import (
    DestructiveDatabaseError,
    validate_destructive_target,
)

DESTRUCTIVE_DSN = "postgresql://jobquest@127.0.0.1:5432/jobquest_it_destructive_abc12345"
DESTRUCTIVE_NAME = "jobquest_it_destructive_abc12345"


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://jobquest@127.0.0.1:5432/jobquest",
        "postgresql://jobquest@127.0.0.1:5432/jobquest_it_disposable_20261221t162000z",
        "postgresql://jobquest@127.0.0.1:5432/jobquest_it_stage3",
        "postgresql://jobquest@127.0.0.1:5432/jobquest_it_destructive_Abc12345",
    ],
)
def test_rejects_protected_or_non_destructive_names(dsn: str) -> None:
    with pytest.raises(DestructiveDatabaseError):
        validate_destructive_target(dsn, DESTRUCTIVE_NAME)


def test_rejects_mismatched_or_missing_designation() -> None:
    with pytest.raises(DestructiveDatabaseError):
        validate_destructive_target(DESTRUCTIVE_DSN, "jobquest_it_disposable_20261221t162000z")
    with pytest.raises(DestructiveDatabaseError):
        validate_destructive_target(DESTRUCTIVE_DSN, "")


@pytest.mark.parametrize(
    "dsn",
    [
        "postgresql://jobquest:secret@127.0.0.1:5432/jobquest_it_destructive_abc12345",
        "postgresql://postgres@127.0.0.1:5432/jobquest_it_destructive_abc12345",
        "postgresql://jobquest@db.internal:5432/jobquest_it_destructive_abc12345",
        "postgresql://jobquest@127.0.0.1:6432/jobquest_it_destructive_abc12345",
        "mysql://jobquest@127.0.0.1:5432/jobquest_it_destructive_abc12345",
        "postgresql://jobquest@127.0.0.1:5432/jobquest_it_destructive_abc12345?sslmode=allow&application_name=x",
    ],
)
def test_rejects_unsafe_dsn_shape(dsn: str) -> None:
    with pytest.raises(DestructiveDatabaseError):
        validate_destructive_target(dsn, DESTRUCTIVE_NAME)


def test_accepts_designated_destructive_database() -> None:
    assert validate_destructive_target(DESTRUCTIVE_DSN, DESTRUCTIVE_NAME) == DESTRUCTIVE_NAME
