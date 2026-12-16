"""Offline tests for the minimal Hermes proxy client and prompt handlers.

These tests never call the network. The live model test is opt-in with
JOBQUEST_RUN_LIVE_MODEL_TEST=1 so the normal suite remains hermetic.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping

import pytest

import scripts.llm_hermes as llm_hermes
from scripts.evaluation import EvaluationError, validate_evaluation_payload
from scripts.llm_adapters import (
    HermesProxyHandlerContext,
    build_hermes_proxy_evaluation_handler,
    build_hermes_proxy_l2_handler,
)
from scripts.llm_calls import LLMCallUncertain
from scripts.llm_hermes import (
    LLMProviderError,
    HermesProxyClient,
    HermesProxyConfig,
    load_hermes_proxy_config,
    managed_hermes_proxy,
)
from scripts.screening import L1Result, ScreeningError


def _manifest(tmp_path: Path) -> Path:
    reference = tmp_path / "reference.md"
    reference.write_text(
        "# L2\nL2 reference material.\n\n# Evaluation\nEvaluation reference material.\n",
        encoding="utf-8",
    )
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        "schema_version: 1\n"
        "references:\n"
        "  - id: local-reference\n"
        f"    path: {reference}\n"
        f"    hash: {hashlib.sha256(reference.read_bytes()).hexdigest()}\n"
        "    stages: [l2, preliminary, final]\n"
        "    mandatory: true\n",
        encoding="utf-8",
    )
    return manifest


def _context(
    tmp_path: Path,
    *,
    resume_evidence: Mapping[str, Any] | None = None,
) -> HermesProxyHandlerContext:
    return HermesProxyHandlerContext(
        config=HermesProxyConfig(
            base_url="http://127.0.0.1:1/v1",
            model="test-model",
        ),
        manifest=_manifest(tmp_path),
        candidate={"name": "Test Candidate"},
        preferences={"schema_version": 1},
        resume_evidence=resume_evidence,
    )


def _l1() -> L1Result:
    return L1Result(
        opportunity_id="opp-test",
        candidate_id="candidate-test",
        policy_id="policy-test",
        result="PASSED",
        evidence={"basis": "test"},
    )


def _opportunity() -> dict[str, Any]:
    return {
        "opportunity_id": "opp-test",
        "job_title": "Engineer",
        "company": "Acme",
        "location": "Remote",
        "description": "Python FastAPI PostgreSQL",
        "canonical_url": "https://example.com/jobs/1",
    }


class _Source:
    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = payload
        self.calls: list[tuple[str, str]] = []
        self.prompts: list[str] = []

    def complete(
        self,
        prompt: str,
        *,
        stage: str,
        purpose: str,
    ) -> Mapping[str, Any]:
        self.calls.append((stage, purpose))
        self.prompts.append(prompt)
        return self.payload


def _l2_payload() -> dict[str, Any]:
    return {
        "content": json.dumps(
            {
                "outcome": "RETAIN",
                "exclusion_rule_id": "",
                "exclusion_reason_codes": [],
                "evidence": {"basis": "test"},
            }
        ),
        "model": "test-model",
        "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
        "cost": 0.001,
        "cost_known": True,
    }


def _evaluation_payload() -> dict[str, Any]:
    return {
        "content": json.dumps(
            validate_evaluation_payload(
                {
                    "technical_alignment": "Strong",
                    "experience_eligibility": "Strong",
                    "overall_suitability": "Strong Match",
                    "recommendation": "Recommended",
                    "confidence": "High",
                    "experience_flexibility": "Confirmed Flexible",
                    "employer_attribution": "Direct employer",
                    "mandatory_barrier": False,
                    "reason_codes": [],
                    "evidence": {"basis": "test"},
                },
                stage="FINAL",
            )
        ),
        "model": "test-model",
        "usage": {"prompt_tokens": 5, "completion_tokens": 6, "total_tokens": 11},
        "cost": 0.002,
        "cost_known": True,
    }


def _inconsistent_evaluation_payload() -> dict[str, Any]:
    """A DHL-like preliminary payload: Moderate/Insufficient
    with Overall Potential."""

    return {
        "content": json.dumps(
            {
                "technical_alignment": "Moderate",
                "experience_eligibility": "Insufficient Evidence",
                "overall_suitability": "Potential Match",
                "recommendation": "Recommended",
                "confidence": "Medium",
                "experience_flexibility": "Not Established",
                "employer_attribution": "Direct employer",
                "mandatory_barrier": False,
                "barrier_evidence": {},
                "barrier_confidence": "",
                "reason_codes": ["project_based_evidence_only"],
                "evidence": {"basis": "preliminary"},
            }
        ),
        "model": "test-model",
        "usage": {"prompt_tokens": 5, "completion_tokens": 6, "total_tokens": 11},
        "cost": 0.002,
        "cost_known": True,
    }


def test_handler_repairs_matrix_inconsistency_and_records_correction(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    source = _Source(_inconsistent_evaluation_payload())
    handler = build_hermes_proxy_evaluation_handler(
        context, provider=source
    )

    result = handler(_opportunity(), stage="PRELIMINARY")

    assert result["technical_alignment"] == "Moderate"
    assert result["experience_eligibility"] == "Insufficient Evidence"
    assert result["overall_suitability"] == "Insufficient Evidence"
    assert result["recommendation"] == "Further Review"
    correction = result["evidence"]["model_output_correction"]
    assert correction["original_overall_suitability"] == "Potential Match"
    assert correction["original_recommendation"] == "Recommended"
    assert correction["expected_overall_suitability"] == "Insufficient Evidence"
    assert correction["expected_recommendation"] == "Further Review"


def test_handler_leaves_dhl_final_consistent_without_correction(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    payload = {
        "content": json.dumps(
            {
                "technical_alignment": "Moderate",
                "experience_eligibility": "Moderate",
                "overall_suitability": "Potential Match",
                "recommendation": "Further Review",
                "confidence": "Medium",
                "experience_flexibility": "Not Established",
                "employer_attribution": "Direct employer",
                "mandatory_barrier": False,
                "reason_codes": [
                    "experience_requirement_unspecified",
                    "project_based_evidence_only",
                ],
                "evidence": {"basis": "dhl final"},
            }
        ),
        "model": "test-model",
        "usage": {"prompt_tokens": 5, "completion_tokens": 6, "total_tokens": 11},
        "cost": 0.002,
        "cost_known": True,
    }
    handler = build_hermes_proxy_evaluation_handler(
        context, provider=_Source(payload)
    )

    result = handler(_opportunity(), stage="FINAL")

    assert result["overall_suitability"] == "Potential Match"
    assert result["recommendation"] == "Further Review"
    assert "model_output_correction" not in result["evidence"]


def test_handler_accepts_consistent_mandatory_barrier(tmp_path: Path) -> None:
    context = _context(tmp_path)
    payload = {
        "content": json.dumps(
            {
                "technical_alignment": "Strong",
                "experience_eligibility": "Strong",
                "overall_suitability": "Not Suitable",
                "recommendation": "Not Recommended",
                "confidence": "High",
                "experience_flexibility": "Confirmed Flexible",
                "employer_attribution": "Direct employer",
                "mandatory_barrier": True,
                "barrier_evidence": {
                    "requirement": "Mandatory certification",
                    "evidence": "Documented record categorically fails it",
                },
                "barrier_confidence": "High",
                "reason_codes": [],
                "evidence": {"basis": "test"},
            }
        ),
        "model": "test-model",
        "usage": {"prompt_tokens": 5, "completion_tokens": 6, "total_tokens": 11},
        "cost": 0.002,
        "cost_known": True,
    }
    handler = build_hermes_proxy_evaluation_handler(
        context, provider=_Source(payload)
    )

    result = handler(_opportunity(), stage="FINAL")

    assert result["overall_suitability"] == "Not Suitable"
    assert result["recommendation"] == "Not Recommended"
    assert "model_output_correction" not in result["evidence"]


def test_handler_rejects_invalid_dimensions(tmp_path: Path) -> None:
    context = _context(tmp_path)
    payload = {
        "content": json.dumps(
            {
                "technical_alignment": "Strong",
                "experience_eligibility": "Unspecified",
                "overall_suitability": "Potential Match",
                "recommendation": "Further Review",
                "confidence": "Medium",
                "experience_flexibility": "Not Established",
                "employer_attribution": "Direct employer",
                "mandatory_barrier": False,
                "reason_codes": [],
                "evidence": {"basis": "test"},
            }
        ),
        "model": "test-model",
        "usage": {"prompt_tokens": 5, "completion_tokens": 6, "total_tokens": 11},
        "cost": 0.002,
        "cost_known": True,
    }
    handler = build_hermes_proxy_evaluation_handler(
        context, provider=_Source(payload)
    )

    with pytest.raises(EvaluationError, match="invalid experience eligibility"):
        handler(_opportunity(), stage="PRELIMINARY")


def test_validation_still_rejects_matrix_mismatch() -> None:
    with pytest.raises(EvaluationError, match="does not match the approved matrix"):
        validate_evaluation_payload(
            {
                "technical_alignment": "Moderate",
                "experience_eligibility": "Insufficient Evidence",
                "overall_suitability": "Potential Match",
                "recommendation": "Recommended",
                "confidence": "Medium",
                "experience_flexibility": "Not Established",
                "employer_attribution": "Direct employer",
                "mandatory_barrier": False,
                "reason_codes": [],
                "evidence": {"basis": "test"},
            },
            stage="PRELIMINARY",
        )


def test_validation_rejects_non_boolean_mandatory_barrier() -> None:
    with pytest.raises(EvaluationError, match="mandatory_barrier must be a boolean"):
        validate_evaluation_payload(
            {
                "technical_alignment": "Strong",
                "experience_eligibility": "Strong",
                "overall_suitability": "Strong Match",
                "recommendation": "Recommended",
                "confidence": "High",
                "experience_flexibility": "Confirmed Flexible",
                "employer_attribution": "Direct employer",
                "mandatory_barrier": "false",
                "reason_codes": [],
                "evidence": {"basis": "test"},
            },
            stage="FINAL",
        )


def _resume_evidence() -> dict[str, Any]:
    return {
        "status": "AVAILABLE",
        "evidence": {
            "status": "EXTRACTED",
            "source_type": "LOCAL_DOCX",
            "input_format": "DOCX",
            "text": "Actual resume text: Python and SQL.",
            "identity": {
                "provider": "local",
                "file_id": "/tmp/resume.docx",
                "name": "resume.docx",
                "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "size_bytes": 123,
                "modified_time": "2026-01-02T03:04:05Z",
                "version": "mtime:1",
                "sha256": "deadbeef",
            },
            "structure": {
                "input_format": "DOCX",
                "paragraph_count": 2,
                "heading_count": 1,
                "table_count": 0,
                "section_count": 1,
                "image_count": 0,
                "page_size": "",
                "header_footer_text": "",
                "warnings": [],
            },
            "extractor": "python-docx-v1",
            "extracted_at": "2026-01-02T03:04:06Z",
            "char_count": 41,
            "line_count": 5,
            "cache_key": "cache-key",
            "warnings": [],
            "errors": [],
        },
    }


def test_handler_prompt_includes_resume_evidence(tmp_path: Path) -> None:
    context = _context(tmp_path, resume_evidence=_resume_evidence())
    source = _Source(_inconsistent_evaluation_payload())
    handler = build_hermes_proxy_evaluation_handler(context, provider=source)

    handler(_opportunity(), stage="PRELIMINARY")

    prompt = source.prompts[-1]
    assert "## Resume evidence (actual document)" in prompt
    assert "local:/tmp/resume.docx" in prompt
    assert "sha256=deadbeef" in prompt
    assert "Actual resume text: Python and SQL." in prompt
    assert "paragraphs=2" in prompt


def test_handler_prompt_marks_unavailable_resume_not_profile(
    tmp_path: Path,
) -> None:
    context = _context(
        tmp_path,
        resume_evidence={
            "status": "UNAVAILABLE",
            "error": {
                "status": "AUTH_FAILED",
                "message": "Hermes Google Workspace token is expired or revoked.",
            },
        },
    )
    source = _Source(_inconsistent_evaluation_payload())
    handler = build_hermes_proxy_evaluation_handler(context, provider=source)

    handler(_opportunity(), stage="PRELIMINARY")

    prompt = source.prompts[-1]
    assert "## Resume evidence status" in prompt
    assert "Resume document access failed: AUTH_FAILED" in prompt
    assert "The structured candidate profile is not a resume" in prompt
    assert "Actual resume text" not in prompt


def test_evaluation_prompt_contains_approved_matrix(tmp_path: Path) -> None:
    from scripts.llm_context import build_evaluation_prompt

    prompt = build_evaluation_prompt(
        manifest=_manifest(tmp_path),
        stage="preliminary",
        candidate={"name": "Test Candidate"},
        preferences={"schema_version": 1},
        opportunity=_opportunity(),
    )

    assert (
        "| Strong | Strong Match | Potential Match | Weak Match | "
        "Insufficient Evidence |"
    ) in prompt
    assert (
        "| Moderate | Potential Match | Potential Match | Weak Match | "
        "Insufficient Evidence |"
    ) in prompt
    assert (
        "| Insufficient Evidence | Insufficient Evidence | Insufficient Evidence | "
        "Insufficient Evidence | Insufficient Evidence |"
    ) in prompt
    assert "| Not Suitable | Not Recommended |" in prompt
    assert "Derive overall_suitability exactly from the matrix." in prompt


def test_handler_builds_prompts_and_validates_structured_output(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    l2_source = _Source(_l2_payload())
    evaluation_source = _Source(_evaluation_payload())

    l2_handler = build_hermes_proxy_l2_handler(
        context, provider=l2_source
    )
    evaluation_handler = build_hermes_proxy_evaluation_handler(
        context, provider=evaluation_source
    )

    l2 = l2_handler(_opportunity(), _l1())
    evaluation = evaluation_handler(_opportunity(), stage="FINAL")

    assert l2_source.calls == [("L2", "contextual_screening")]
    assert evaluation_source.calls == [("FINAL", "final_evaluation")]
    assert l2["outcome"] == "RETAIN"
    assert l2["cost"] == 0.001
    assert l2["cost_known"] is True
    assert l2["usage"]["total_tokens"] == 7
    assert evaluation["overall_suitability"] == "Strong Match"
    assert evaluation["recommendation"] == "Recommended"
    assert evaluation["cost"] == 0.002
    assert evaluation["cost_known"] is True


def test_l2_handler_rejects_non_mapping_evidence(tmp_path: Path) -> None:
    context = _context(tmp_path)
    source = _Source(
        {
            "content": json.dumps(
                {
                    "outcome": "RETAIN",
                    "exclusion_rule_id": "",
                    "exclusion_reason_codes": [],
                    "evidence": "not an object",
                }
            ),
            "model": "test-model",
            "usage": {},
            "cost": None,
            "cost_known": False,
        }
    )
    handler = build_hermes_proxy_l2_handler(context, provider=source)
    with pytest.raises(ScreeningError, match="L2 evidence must be an object"):
        handler(_opportunity(), _l1())


def test_l2_handler_rejects_non_string_exclusion_rule_id(tmp_path: Path) -> None:
    context = _context(tmp_path)
    source = _Source(
        {
            "content": json.dumps(
                {
                    "outcome": "EXCLUDE",
                    "exclusion_rule_id": ["ctx-1"],
                    "exclusion_reason_codes": ["ctx_reason"],
                    "evidence": {"basis": "test"},
                }
            ),
            "model": "test-model",
            "usage": {},
            "cost": None,
            "cost_known": False,
        }
    )
    handler = build_hermes_proxy_l2_handler(context, provider=source)
    with pytest.raises(ScreeningError, match="L2 exclusion_rule_id must be a string"):
        handler(_opportunity(), _l1())


def test_l2_handler_rejects_non_list_exclusion_reason_codes(
    tmp_path: Path,
) -> None:
    context = _context(tmp_path)
    source = _Source(
        {
            "content": json.dumps(
                {
                    "outcome": "EXCLUDE",
                    "exclusion_rule_id": "ctx-1",
                    "exclusion_reason_codes": {"reason": "ctx_reason"},
                    "evidence": {"basis": "test"},
                }
            ),
            "model": "test-model",
            "usage": {},
            "cost": None,
            "cost_known": False,
        }
    )
    handler = build_hermes_proxy_l2_handler(context, provider=source)
    with pytest.raises(
        ScreeningError, match="L2 exclusion_reason_codes must be a string or list"
    ):
        handler(_opportunity(), _l1())


def test_invalid_json_is_rejected_by_both_stages(tmp_path: Path) -> None:
    context = _context(tmp_path)
    bad = _Source(
        {
            "content": "not json",
            "model": "test-model",
            "usage": {},
            "cost": None,
            "cost_known": False,
        }
    )

    l2_handler = build_hermes_proxy_l2_handler(
        context, provider=bad
    )
    evaluation_handler = build_hermes_proxy_evaluation_handler(
        context, provider=bad
    )

    with pytest.raises(Exception, match="invalid JSON"):
        l2_handler(_opportunity(), _l1())
    with pytest.raises(Exception, match="invalid JSON"):
        evaluation_handler(_opportunity(), stage="FINAL")


def test_provider_errors_are_wrapped_per_stage(tmp_path: Path) -> None:
    context = _context(tmp_path)

    class _FailingSource:
        def __init__(self, error: BaseException) -> None:
            self.error = error

        def complete(
            self,
            prompt: str,
            *,
            stage: str,
            purpose: str,
        ) -> Mapping[str, Any]:
            raise self.error

    from scripts.screening import ScreeningError
    from scripts.evaluation import EvaluationError

    with pytest.raises(ScreeningError, match="request failed"):
        build_hermes_proxy_l2_handler(
            context, provider=_FailingSource(LLMProviderError("boom"))
        )(_opportunity(), _l1())
    with pytest.raises(EvaluationError, match="request failed"):
        build_hermes_proxy_evaluation_handler(
            context, provider=_FailingSource(LLMProviderError("boom"))
        )(_opportunity(), stage="FINAL")


def test_uncertain_proxy_errors_propagate(tmp_path: Path) -> None:
    context = _context(tmp_path)

    class _UncertainSource:
        def complete(
            self,
            prompt: str,
            *,
            stage: str,
            purpose: str,
        ) -> Mapping[str, Any]:
            raise LLMCallUncertain("uncertain")

    handler = build_hermes_proxy_l2_handler(
        context, provider=_UncertainSource()
    )
    with pytest.raises(LLMCallUncertain):
        handler(_opportunity(), _l1())


def test_client_sends_model_and_parses_content_usage_cost() -> None:
    seen: list[dict[str, Any]] = []

    def transport(
        payload: Mapping[str, Any],
        base_url: str,
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        seen.append(dict(payload))
        assert base_url == "http://127.0.0.1:9999/v1"
        assert timeout_seconds == 12.5
        return {
            "choices": [
                {
                    "message": {
                        "content": [
                            {"type": "text", "text": '{"outcome":"RETAIN"}'}
                        ]
                    }
                }
            ],
            "model": "server-model",
            "usage": {
                "prompt_tokens": 1,
                "completion_tokens": 2,
                "total_tokens": 3,
            },
            "cost": 0.02,
        }

    client = HermesProxyClient(
        HermesProxyConfig(
            base_url="http://127.0.0.1:9999/v1",
            model="selected-model",
            timeout_seconds=12.5,
            max_output_tokens=64,
        ),
        transport=transport,
    )
    result = client.complete(
        "prompt", stage="L2", purpose="test"
    )

    assert len(seen) == 1
    assert seen[0]["model"] == "selected-model"
    assert seen[0]["temperature"] == 0
    assert seen[0]["max_tokens"] == 64
    assert seen[0]["messages"] == [
        {"role": "user", "content": "prompt"}
    ]
    assert result["content"] == '{"outcome":"RETAIN"}'
    assert result["model"] == "server-model"
    assert result["usage"]["total_tokens"] == 3
    assert result["cost"] == 0.02
    assert result["cost_known"] is True
    assert set(result) >= {"content", "model", "usage", "cost", "cost_known"}


def _start_server(
    *,
    status: int = 200,
    body: bytes | None = None,
) -> tuple[ThreadingHTTPServer, list[dict[str, str]], threading.Thread]:
    captured: list[dict[str, str]] = []
    payload = body if body is not None else (
        b'{"choices":[{"message":{"content":"ok"}}],"model":"server-model",'
        b'"usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}'
    )

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - http.server API
            length = int(self.headers.get("content-length", "0"))
            self.rfile.read(length)
            captured.append(dict(self.headers))
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.captured = captured  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, captured, thread


def test_transport_sends_no_authorization_header() -> None:
    server, captured, thread = _start_server()
    try:
        port = server.server_port
        client = HermesProxyClient(
            HermesProxyConfig(
                base_url=f"http://127.0.0.1:{port}/v1",
                model="test-model",
            )
        )
        result = client.complete("hello", stage="L2", purpose="test")
        assert result["content"] == "ok"
        assert captured
        assert all(
            key.lower() != "authorization" for key in captured[0]
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_http_4xx_is_known_failure_and_5xx_is_uncertain() -> None:
    server, _, thread = _start_server(status=400, body=b"bad request")
    try:
        client = HermesProxyClient(
            HermesProxyConfig(
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
                model="test-model",
            )
        )
        with pytest.raises(LLMProviderError, match="HTTP 400"):
            client.complete("hello", stage="L2", purpose="test")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    server, _, thread = _start_server(status=500, body=b"upstream down")
    try:
        client = HermesProxyClient(
            HermesProxyConfig(
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
                model="test-model",
            )
        )
        with pytest.raises(LLMCallUncertain, match="HTTP 500"):
            client.complete("hello", stage="L2", purpose="test")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_non_json_response_is_a_known_failure() -> None:
    server, _, thread = _start_server(body=b"not json")
    try:
        client = HermesProxyClient(
            HermesProxyConfig(
                base_url=f"http://127.0.0.1:{server.server_port}/v1",
                model="test-model",
            )
        )
        with pytest.raises(LLMProviderError, match="non-JSON"):
            client.complete("hello", stage="L2", purpose="test")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_config_requires_model_and_positive_limits() -> None:
    with pytest.raises(Exception, match="model is required"):
        HermesProxyConfig(base_url="http://127.0.0.1:8645/v1", model="")
    with pytest.raises(Exception, match="max_output_tokens"):
        HermesProxyConfig(
            base_url="http://127.0.0.1:8645/v1",
            model="model",
            max_output_tokens=0,
        )


def test_load_uses_existing_hermes_model_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBQUEST_HERMES_PROXY_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.setattr(
        llm_hermes, "hermes_selected_model", lambda: "selected/model"
    )
    config = load_hermes_proxy_config()
    assert config.base_url == "http://127.0.0.1:9999/v1"
    assert config.model == "selected/model"


def test_managed_proxy_refuses_occupied_port() -> None:
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    try:
        port = blocker.getsockname()[1]
        with pytest.raises(Exception, match="already in use"):
            managed_hermes_proxy(f"http://127.0.0.1:{port}/v1")
    finally:
        blocker.close()


def test_managed_proxy_stops_and_releases_port(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    fake_hermes = tmp_path / "fake-hermes"
    fake_hermes.write_text(
        "#!/usr/bin/env python3\n"
        "from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n"
        "import json\n"
        f"PORT = {port}\n"
        "class Handler(BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        if self.path == '/health':\n"
        "            body = b'{\"authenticated\": true}'\n"
        "            self.send_response(200)\n"
        "        else:\n"
        "            body = b'{}'\n"
        "            self.send_response(404)\n"
        "        self.send_header('Content-Type', 'application/json')\n"
        "        self.send_header('Content-Length', str(len(body)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(body)\n"
        "    def do_POST(self):\n"
        "        length = int(self.headers.get('content-length', '0'))\n"
        "        self.rfile.read(length)\n"
        "        body = b'{\"choices\":[{\"message\":{\"content\":\"ok\"}}],"
        "\"model\":\"fake\",\"usage\":{}}'\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Type', 'application/json')\n"
        "        self.send_header('Content-Length', str(len(body)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(body)\n"
        "    def log_message(self, format: str, *args: object) -> None:\n"
        "        return None\n"
        "ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()\n",
        encoding="utf-8",
    )
    os.chmod(fake_hermes, 0o755)
    monkeypatch.setattr(llm_hermes.shutil, "which", lambda name: str(fake_hermes))

    url = f"http://127.0.0.1:{port}/v1"
    with managed_hermes_proxy(url) as endpoint:
        assert endpoint == url
        connection = socket.create_connection(("127.0.0.1", port), timeout=2)
        connection.close()

    probe = socket.socket()
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        probe.bind(("127.0.0.1", port))
    except OSError:
        pytest.fail("managed Hermes proxy did not release its port")
    finally:
        probe.close()
