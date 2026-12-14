"""Shared offline test configuration.

The default test suite is explicitly JSON-backed so it never requires a live
PostgreSQL service. Operational PostgreSQL selection is exercised separately
with injected fakes and by asserting that missing configuration fails closed.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _offline_json_persistence(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setenv("JOBQUEST_PERSISTENCE", "json")
    monkeypatch.setenv("JOBQUEST_DATA_DIR", str(tmp_path / "jobquest-offline"))
