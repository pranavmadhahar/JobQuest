"""Tests for the isolated native Hermes JobQuest broker plugin.

These tests use a fake ``ctx.llm`` and fake runner dependencies. They do not
make live model calls or contact a database unless a separate integration test
does.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Callable

import pytest

from plugins.hermes_broker import broker
from plugins.hermes_broker import register


ROOT = broker._PROJECT_ROOT


class FakeLLM:
    def __init__(self, responder: Callable[[dict[str, Any]], Any]):
        self.responder = responder
        self.calls: list[dict[str, Any]] = []

    def complete_structured(self, **kwargs: Any) -> SimpleNamespace:
        self.calls.append(kwargs)
        outcome = self.responder(kwargs)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(
            parsed=outcome,
            text=json.dumps(outcome, default=str),
            provider="fake",
            model="fake-model",
        )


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
        handler: Callable[..., str],
        **kwargs: Any,
    ) -> None:
        self.tools.append(
            {
                "name": name,
                "toolset": toolset,
                "schema": schema,
                "handler": handler,
            }
        )


@pytest.fixture
def config_paths(tmp_path, monkeypatch):
    candidate = tmp_path / "candidate.yaml"
    preferences = tmp_path / "preferences.yaml"
    candidate.write_text("schema_version: 1\n", encoding="utf-8")
    preferences.write_text("schema_version: 1\n", encoding="utf-8")
    monkeypatch.setattr(broker, "CANDIDATE_PATH", candidate)
    monkeypatch.setattr(broker, "PREFERENCES_PATH", preferences)
    monkeypatch.setattr(broker, "MANIFEST_PATH", ROOT / "references/manifest.yaml")
    return candidate, preferences


def _opp() -> dict[str, object]:
    return {
        "opportunity_id": "opp-1",
        "job_title": "Backend Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "Python FastAPI PostgreSQL",
        "canonical_url": "https://example.com/jobs/1",
    }


def _l1():
    from scripts.screening import L1Result

    return L1Result(
        opportunity_id="opp-1",
        candidate_id="candidate",
        policy_id="policy",
        result="PASSED",
        evidence={"basis": "test"},
    )


def _valid_evaluation(stage: str) -> dict[str, Any]:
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
        "evidence": {"basis": "test", "stage": stage.lower()},
    }


def test_register_registers_tasks_and_one_tool(config_paths):
    llm = FakeLLM(lambda kwargs: {"outcome": "RETAIN", "evidence": {}})
    ctx = FakeCtx(llm)

    register(ctx)

    assert [key for key, _ in ctx.tasks] == [
        "jobquest_l2",
        "jobquest_evaluation",
    ]
    assert len(ctx.tools) == 1
    tool = ctx.tools[0]
    assert tool["name"] == "jobquest_run"
    assert tool["toolset"] == "jobquest"
    parameters = tool["schema"]["parameters"]
    assert parameters["required"] == ["run_id", "raw_listings"]
    assert parameters["additionalProperties"] is False
    assert set(parameters["properties"]) == {
        "run_id",
        "raw_listings",
        "l1_rules",
        "research",
        "verification_attempts",
        "optional_verification_opportunities",
        "default_research",
        "default_verification_attempts",
    }


def test_tool_rejects_unknown_fields_and_empty_listings(config_paths):
    llm = FakeLLM(lambda kwargs: {"outcome": "RETAIN", "evidence": {}})
    ctx = FakeCtx(llm)
    register(ctx)
    handler = ctx.tools[0]["handler"]

    response = json.loads(
        handler({"run_id": "r", "raw_listings": [], "extra": 1})
    )
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_ARGUMENT"

    response = json.loads(handler({"run_id": "r", "raw_listings": {}}))
    assert response["ok"] is False
    assert response["error"]["code"] == "INVALID_ARGUMENT"


def test_tool_delegates_to_runner_with_explicit_handlers(
    config_paths, monkeypatch
):
    from scripts.pipeline import PipelineDependencies

    llm = FakeLLM(lambda kwargs: {"outcome": "RETAIN", "evidence": {}})
    ctx = FakeCtx(llm)
    register(ctx)
    handler = ctx.tools[0]["handler"]

    captured: dict[str, Any] = {}
    dependencies = PipelineDependencies()

    def fake_build_dependencies():
        return None, dependencies

    def fake_run_pipeline(**kwargs):
        captured["kwargs"] = kwargs
        captured["dependencies"] = kwargs["dependencies"]
        return SimpleNamespace(
            to_dict=lambda: {"run_id": "run-1", "status": "Completed"}
        )

    monkeypatch.setattr(broker, "_build_dependencies", fake_build_dependencies)
    monkeypatch.setattr(broker, "_run_pipeline", fake_run_pipeline)

    response = json.loads(
        handler(
            {
                "run_id": "run-1",
                "raw_listings": [{"job_title": "Engineer", "company": "Acme"}],
                "research": {"opp-1": {"basis": "test"}},
                "verification_attempts": {"opp-1": []},
                "default_research": {"basis": "default"},
                "default_verification_attempts": [
                    {"dimension": "accessibility", "attempted": False,
                     "outcome": "not_provided"}
                ],
                "optional_verification_opportunities": ["opp-1"],
            }
        )
    )

    assert response["ok"] is True
    assert response["status"] == "Completed"
    assert response["result"]["run_id"] == "run-1"
    assert captured["kwargs"]["run_id"] == "run-1"
    assert captured["kwargs"]["raw_listings"] == [
        {"job_title": "Engineer", "company": "Acme"}
    ]
    assert captured["kwargs"]["allow_offline_handlers"] is False
    assert callable(captured["kwargs"]["l2_handler"])
    assert callable(captured["kwargs"]["evaluation_handler"])
    deps = captured["dependencies"]
    assert callable(deps.l2_handler)
    assert callable(deps.evaluation_handler)
    assert callable(deps.l2_correction_handler)
    assert deps.research == {"opp-1": {"basis": "test"}}
    assert deps.verification_attempts == {"opp-1": []}
    assert deps.default_research == {"basis": "default"}
    assert deps.default_verification_attempts == (
        {"dimension": "accessibility", "attempted": False,
         "outcome": "not_provided"},
    )
    assert deps.optional_verification_opportunities == {"opp-1"}


def test_l2_handler_uses_task_and_no_overrides(config_paths):
    llm = FakeLLM(
        lambda kwargs: {"outcome": "RETAIN", "evidence": {"basis": "test"}}
    )
    handler = broker._make_l2_handler(llm)

    result = handler(_opp(), _l1())

    assert result["outcome"] == "RETAIN"
    assert len(llm.calls) == 1
    call = llm.calls[0]
    assert call["task"] == "jobquest_l2"
    assert "provider" not in call
    assert "model" not in call
    assert "agent_id" not in call
    assert "profile" not in call
    assert call["json_schema"] is broker.L2_OUTPUT_SCHEMA


def test_evaluation_handler_uses_task_and_no_overrides(config_paths):
    llm = FakeLLM(
        lambda kwargs: _valid_evaluation(
            "FINAL" if "FINAL" in kwargs["instructions"] else "PRELIMINARY"
        )
    )
    handler = broker._make_evaluation_handler(llm)

    preliminary = handler(_opp(), stage="PRELIMINARY", prior=None)
    final = handler(_opp(), stage="FINAL", prior={"version": 1})

    assert preliminary["overall_suitability"] == "Strong Match"
    assert final["overall_suitability"] == "Strong Match"
    assert [call["task"] for call in llm.calls] == [
        "jobquest_evaluation",
        "jobquest_evaluation",
    ]
    assert all(
        "provider" not in call and "model" not in call and "profile" not in call
        for call in llm.calls
    )


def test_correction_handler_uses_l2_task_and_reason(config_paths):
    def responder(kwargs: dict[str, Any]) -> dict[str, Any]:
        if "Correction" in kwargs["instructions"]:
            return {"outcome": "RETAIN", "evidence": {"basis": "corrected"}}
        return {"outcome": "bogus", "evidence": {}}

    llm = FakeLLM(responder)
    handler = broker._make_l2_correction_handler(llm)

    result = handler(_opp(), _l1(), "invalid outcome")

    assert result["outcome"] == "RETAIN"
    assert len(llm.calls) == 1
    assert llm.calls[0]["task"] == "jobquest_l2"
    assert "invalid outcome" in llm.calls[0]["instructions"]


def test_l2_handler_propagates_provider_errors(config_paths):
    from scripts.llm_calls import LLMCallProviderError

    llm = FakeLLM(
        lambda kwargs: LLMCallProviderError(
            "provider failure",
            http_status=500,
            provider="nous",
            model="upstage/solar-mini-4-5:free",
        )
    )
    handler = broker._make_l2_handler(llm)

    with pytest.raises(LLMCallProviderError):
        handler(_opp(), _l1())


def test_l2_handler_returns_invalid_payload_for_schema_failure(config_paths):
    llm = FakeLLM(lambda kwargs: None)
    handler = broker._make_l2_handler(llm)

    result = handler(_opp(), _l1())

    assert result == {"outcome": "INVALID", "evidence": {}}
