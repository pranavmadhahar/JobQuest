#!/usr/bin/env python3
"""Verify a real Hermes-authenticated Nous proxy call outside pytest.

This is an explicit, read-only integration check. It starts and stops the
managed local proxy, sends an ordinary completion, and runs the real L2 and
final evaluation handlers against a minimal fixture. It prints the model,
content, usage, cost, and structured L2/evaluation results.

It never reads or writes a JobQuest database, Google Sheet, or Gmail state,
and it does not select a provider or model: the model is whatever the existing
Hermes configuration selects.
"""

from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from scripts.evaluation import EvaluationError, validate_evaluation_payload
from scripts.llm_adapters import (
    HermesProxyHandlerContext,
    build_hermes_proxy_evaluation_handler,
    build_hermes_proxy_l2_handler,
)
from scripts.llm_hermes import (
    HermesProxyClient,
    HermesProxyError,
    load_hermes_proxy_config,
    managed_hermes_proxy,
)
from scripts.screening import L1Result


def main() -> int:
    config = load_hermes_proxy_config()
    try:
        with tempfile.TemporaryDirectory(prefix="jobquest-real-handlers-") as directory:
            tmp = Path(directory)
            reference = tmp / "reference.md"
            reference.write_text(
                "# L2\nL2 reference material.\n\n"
                "# Evaluation\nEvaluation reference material.\n",
                encoding="utf-8",
            )
            manifest = tmp / "manifest.yaml"
            manifest.write_text(
                "schema_version: 1\n"
                "references:\n"
                "  - id: local-reference\n"
                f"    path: {reference}\n"
                "    stages: [l2, preliminary, final]\n"
                "    mandatory: true\n",
                encoding="utf-8",
            )

            with managed_hermes_proxy(config.base_url) as endpoint:
                config = replace(config, base_url=endpoint)
                client = HermesProxyClient(config)
                simple = client.complete(
                    "Reply with exactly: OK",
                    stage="live_integration",
                    purpose="manual verification",
                )
                context = HermesProxyHandlerContext(
                    config=config,
                    manifest=manifest,
                    candidate={"name": "Test Candidate"},
                    preferences={"schema_version": 1},
                )
                l2_handler = build_hermes_proxy_l2_handler(context)
                evaluation_handler = build_hermes_proxy_evaluation_handler(context)
                opportunity = {
                    "opportunity_id": "opp-real",
                    "job_title": "Senior Python Engineer",
                    "company": "Example Corp",
                    "location": "Remote",
                    "description": (
                        "Python, FastAPI, PostgreSQL, distributed systems."
                    ),
                    "canonical_url": "https://example.com/jobs/real",
                }
                l1 = L1Result(
                    opportunity_id="opp-real",
                    candidate_id="candidate-test",
                    policy_id="policy-test",
                    result="PASSED",
                    evidence={"basis": "test"},
                )
                l2 = l2_handler(opportunity, l1)
                evaluation = evaluation_handler(opportunity, stage="FINAL")
                validate_evaluation_payload(evaluation, stage="FINAL")

        payload = {
            "ok": True,
            "model": simple["model"],
            "simple_content": simple["content"],
            "simple_usage": simple["usage"],
            "simple_cost": simple["cost"],
            "simple_cost_known": simple["cost_known"],
            "endpoint": endpoint,
            "l2_outcome": l2["outcome"],
            "l2_cost": l2.get("cost"),
            "l2_cost_known": l2.get("cost_known"),
            "l2_usage": l2.get("usage"),
            "evaluation": {
                "technical_alignment": evaluation["technical_alignment"],
                "experience_eligibility": evaluation["experience_eligibility"],
                "overall_suitability": evaluation["overall_suitability"],
                "recommendation": evaluation["recommendation"],
                "confidence": evaluation["confidence"],
                "experience_flexibility": evaluation["experience_flexibility"],
                "employer_attribution": evaluation["employer_attribution"],
                "mandatory_barrier": evaluation["mandatory_barrier"],
                "reason_codes": evaluation.get("reason_codes", []),
                "cost": evaluation.get("cost"),
                "cost_known": evaluation.get("cost_known"),
                "usage": evaluation.get("usage"),
            },
            "evaluation_schema_ok": True,
        }
        print(json.dumps(payload, indent=2, sort_keys=True))
        if not simple["content"].strip():
            print("FAIL: the proxy returned empty content", file=sys.stderr)
            return 1
        if simple["model"] != config.model:
            print(
                f"FAIL: expected model {config.model!r}, "
                f"got {simple['model']!r}",
                file=sys.stderr,
            )
            return 1
        if l2.get("outcome") not in {"RETAIN", "REJECT"}:
            print("FAIL: L2 returned an invalid outcome", file=sys.stderr)
            return 1
        return 0
    except (HermesProxyError, EvaluationError, OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
