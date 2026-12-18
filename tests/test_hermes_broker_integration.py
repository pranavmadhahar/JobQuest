"""Disposable PostgreSQL integration tests for the native Hermes broker.

The broker is exercised through the real plugin tool handler and the existing
JobQuest runner against a disposable migrated database. The database URL comes
from JOBQUEST_IT_DATABASE_URL; the test never creates or drops it.
"""

from __future__ import annotations

import importlib.util
import json
import os
import uuid
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

DSN = os.environ.get("JOBQUEST_IT_BROKER_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="set JOBQUEST_IT_BROKER_DATABASE_URL to a disposable migrated database",
)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = str((ROOT / "references/manifest.yaml").resolve())


def _load_offline_helpers():
    spec = importlib.util.spec_from_file_location(
        "jq_broker_integration_helpers",
        ROOT / "tests/test_jobquest_run_offline.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helpers = _load_offline_helpers()


def _raw(index: str, *, with_url: bool = True) -> dict[str, Any]:
    raw = helpers._raw(index)
    suffix = uuid.uuid4().hex[:8]
    raw["ingest_key"] = f"posting:jooble:broker-{suffix}"
    raw["source_job_id"] = f"broker-{suffix}"
    raw["source_posting_id"] = f"broker-{suffix}"
    raw["raw_listing_id"] = f"raw_broker_{suffix}"
    if with_url:
        raw["canonical_url"] = f"https://example.com/broker/{suffix}"
        raw["job_url"] = raw["canonical_url"]
    else:
        raw["canonical_url"] = ""
        raw["job_url"] = ""
    raw["retrieved_at"] = "2026-12-18T00:00:00Z"
    raw["first_seen_at"] = "2026-12-18T00:00:00Z"
    raw["last_seen_at"] = "2026-12-18T00:00:00Z"
    raw["posted_at"] = "2026-12-17T00:00:00Z"
    return raw


class FakeLLM:
    def __init__(
        self,
        l2: list[Any] | None = None,
        evaluation: list[Any] | None = None,
    ):
        self.l2 = deque(l2 or [])
        self.evaluation = deque(evaluation or [])
        self.calls: list[dict[str, Any]] = []

    def complete_structured(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        task = kwargs["task"]
        queue = self.l2 if task == "jobquest_l2" else self.evaluation
        outcome = queue.popleft() if queue else self._valid_output(task)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(
            parsed=outcome,
            text=json.dumps(outcome, default=str),
            provider="fake",
            model="fake-model",
        )

    @staticmethod
    def _valid_output(task: str) -> dict[str, Any]:
        if task == "jobquest_l2":
            return {"outcome": "RETAIN", "evidence": {"basis": "fake"}}
        return {
            "technical_alignment": "Strong",
            "experience_eligibility": "Strong",
            "overall_suitability": "Strong Match",
            "recommendation": "Recommended",
            "confidence": "High",
            "experience_flexibility": "Confirmed Flexible",
            "employer_attribution": "Direct employer",
            "mandatory_barrier": False,
            "reason_codes": [],
            "evidence": {"basis": "fake"},
        }


class FakeCtx:
    def __init__(self, llm: FakeLLM):
        self.llm = llm
        self.tasks: list[tuple[str, dict[str, Any]]] = []
        self.tools: list[dict[str, Any]] = []

    def register_auxiliary_task(self, key: str, **kwargs: Any) -> None:
        self.tasks.append((key, kwargs))

    def register_tool(
        self,
        name: str,
        toolset: str,
        schema: dict[str, Any],
        handler: Any,
        **kwargs: Any,
    ) -> None:
        self.tools.append(
            {"name": name, "toolset": toolset, "schema": schema, "handler": handler}
        )


def _tool(llm: FakeLLM) -> Any:
    from plugins.hermes_broker import register

    ctx = FakeCtx(llm)
    register(ctx)
    assert len(ctx.tools) == 1
    return ctx.tools[0]["handler"]


@pytest.fixture
def plugin_config(tmp_path, monkeypatch):
    from plugins.hermes_broker import broker

    candidate = tmp_path / "candidate.yaml"
    preferences = tmp_path / "preferences.yaml"
    candidate.write_text("schema_version: 1\n", encoding="utf-8")
    preferences.write_text("schema_version: 1\n", encoding="utf-8")
    monkeypatch.setattr(broker, "CANDIDATE_PATH", candidate)
    monkeypatch.setattr(broker, "PREFERENCES_PATH", preferences)
    monkeypatch.setattr(broker, "MANIFEST_PATH", MANIFEST)
    monkeypatch.setenv("JOBQUEST_DATABASE_URL", DSN)
    return candidate, preferences


def _scalar(conn: psycopg.Connection, sql: str, params: tuple[Any, ...] = ()) -> Any:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


def _rows(conn: psycopg.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _defaults() -> dict[str, Any]:
    return {
        "default_research": {"basis": "test"},
        "default_verification_attempts": [
            {
                "dimension": "accessibility",
                "attempted": True,
                "outcome": "reachable",
                "http_status": 200,
            },
            {
                "dimension": "listing_activity",
                "attempted": True,
                "outcome": "active",
            },
            {
                "dimension": "application_destination",
                "attempted": True,
                "outcome": "verified_accepting",
                "http_status": 200,
            },
        ],
    }


def test_plugin_normal_completion_uses_real_pipeline_and_ledger(
    plugin_config,
):
    from plugins.hermes_broker import broker

    run_id = f"it-broker-normal-{uuid.uuid4().hex[:8]}"
    raw = _raw("normal")
    llm = FakeLLM(
        l2=[{"outcome": "RETAIN", "evidence": {"basis": "fake"}}],
        evaluation=[FakeLLM._valid_output("jobquest_evaluation")] * 4,
    )
    handler = _tool(llm)

    output = json.loads(
        handler(
            {
                "run_id": run_id,
                "raw_listings": [raw],
                **_defaults(),
            }
        )
    )

    assert output["ok"] is True, output
    assert output["status"] == "Completed", output
    assert output["result"]["run_id"] == run_id

    with psycopg.connect(DSN) as conn:
        assert _scalar(
            conn,
            "SELECT status FROM runs WHERE run_id=%s",
            (run_id,),
        ) == "Completed"
        statuses = _rows(
            conn,
            "SELECT logical_call_id, status FROM llm_calls "
            "WHERE scope=%s ORDER BY attempt",
            (run_id,),
        )
        l2_calls = [row for row in statuses if row[0].startswith("l2:")]
        eval_calls = [row for row in statuses if row[0].startswith("eval:")]
        assert l2_calls, statuses
        assert eval_calls, statuses
        assert all(status == "SUCCEEDED" for _, status in l2_calls + eval_calls), statuses
        assert len(llm.calls) >= 2
        assert {call["task"] for call in llm.calls} == {
            "jobquest_l2",
            "jobquest_evaluation",
        }
        assert all(
            "provider" not in call and "model" not in call
            for call in llm.calls
        )


def test_plugin_invalid_l2_output_is_corrected_and_ledger_records_it(
    plugin_config,
):
    run_id = f"it-broker-invalid-{uuid.uuid4().hex[:8]}"
    raw = _raw("invalid")
    llm = FakeLLM(
        l2=[{"outcome": "bogus"}, {"outcome": "RETAIN", "evidence": {"basis": "corrected"}}],
        evaluation=[FakeLLM._valid_output("jobquest_evaluation")] * 4,
    )
    handler = _tool(llm)

    output = json.loads(
        handler(
            {
                "run_id": run_id,
                "raw_listings": [raw],
                **_defaults(),
            }
        )
    )

    assert output["ok"] is True, output
    assert output["status"] == "Completed", output

    with psycopg.connect(DSN) as conn:
        rows = _rows(
            conn,
            "SELECT status, count(*) FROM llm_calls "
            "WHERE scope=%s AND position('l2:' in logical_call_id) = 1 "
            "GROUP BY status",
            (run_id,),
        )
        assert ("INVALID_OUTPUT", 1) in rows, rows
        correction = _rows(
            conn,
            "SELECT logical_call_id FROM llm_calls "
            "WHERE scope=%s AND status='SUCCEEDED' "
            "AND logical_call_id LIKE '%%' || %s",
            (run_id, ":correction:1"),
        )
        assert len(correction) == 1, correction


def test_plugin_deferred_l2_resumes_and_completes(plugin_config):
    from scripts.llm_calls import LLMCallRateLimited

    run_id = f"it-broker-deferred-{uuid.uuid4().hex[:8]}"
    raw = _raw("deferred")
    first_llm = FakeLLM(
        l2=[
            LLMCallRateLimited(
                "rate limited",
                http_status=429,
                headers={"Retry-After": "60"},
                body={"error": {"code": "rate_limited"}},
                provider="nous",
                model="upstage/solar-mini-4-5:free",
            )
        ],
        evaluation=[FakeLLM._valid_output("jobquest_evaluation")] * 4,
    )
    handler = _tool(first_llm)

    first = json.loads(
        handler({"run_id": run_id, "raw_listings": [raw]})
    )
    assert first["ok"] is True, first
    assert first["status"] == "Partial", first

    with psycopg.connect(DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE llm_calls SET next_eligible_at=now() - interval '1 hour' "
                "WHERE scope=%s AND status='DEFERRED'",
                (run_id,),
            )
            assert cur.rowcount == 1
        conn.commit()

    with psycopg.connect(DSN) as conn:
        opportunity_id = _scalar(
            conn,
            "SELECT opportunity_id FROM opportunities WHERE canonical_url=%s",
            (raw["canonical_url"],),
        )
    attempts = [
        {
            "dimension": "accessibility",
            "attempted": True,
            "outcome": "reachable",
            "http_status": 200,
        },
        {
            "dimension": "listing_activity",
            "attempted": True,
            "outcome": "active",
        },
        {
            "dimension": "application_destination",
            "attempted": True,
            "outcome": "verified_accepting",
            "http_status": 200,
        },
    ]

    second_llm = FakeLLM(
        l2=[{"outcome": "RETAIN", "evidence": {"basis": "resumed"}}],
        evaluation=[FakeLLM._valid_output("jobquest_evaluation")] * 4,
    )
    second_handler = _tool(second_llm)
    second = json.loads(
        second_handler(
            {
                "run_id": run_id,
                "raw_listings": [raw],
                "verification_attempts": {opportunity_id: attempts},
                "default_research": {"basis": "test"},
                **_defaults(),
            }
        )
    )
    assert second["ok"] is True, second
    assert second["status"] == "Completed", second

    with psycopg.connect(DSN) as conn:
        statuses = [
            row[0]
            for row in _rows(
                conn,
                "SELECT status FROM llm_calls "
                "WHERE scope=%s AND logical_call_id=%s "
                "AND position('l2:' in logical_call_id) = 1 "
                "ORDER BY attempt",
                (run_id, first["result"]["coverage"]["deferred_llm_calls"][0]["logical_call_id"]),
            )
        ]
        assert statuses == ["DEFERRED", "SUCCEEDED"], statuses


def test_plugin_provider_error_persists_failure_and_releases_lock(
    plugin_config,
):
    from scripts.llm_calls import LLMCallProviderError

    run_id = f"it-broker-error-{uuid.uuid4().hex[:8]}"
    raw = _raw("error")
    llm = FakeLLM(
        l2=[
            LLMCallProviderError(
                "provider failure",
                http_status=500,
                provider="nous",
                model="upstage/solar-mini-4-5:free",
            )
        ]
    )
    handler = _tool(llm)

    output = json.loads(
        handler(
            {
                "run_id": run_id,
                "raw_listings": [raw],
                **_defaults(),
            }
        )
    )

    assert output["ok"] is False, output
    assert output.get("status") in {"ERROR", "FAILED", None} or output.get(
        "error"
    ), output

    with psycopg.connect(DSN) as conn:
        rows = _rows(
            conn,
            "SELECT status, count(*) FROM llm_calls "
            "WHERE scope=%s AND position('l2:' in logical_call_id) = 1 "
            "GROUP BY status",
            (run_id,),
        )
        assert ("FAILED_KNOWN", 1) in rows, rows
        assert not any(status == "DEFERRED" for status, _ in rows), rows
        locks = _scalar(
            conn,
            "SELECT count(*) FROM pg_locks "
            "WHERE locktype='advisory' AND classid=0 "
            "AND objid=hashtext(%s)",
            (run_id,),
        )
        assert locks == 0, locks
