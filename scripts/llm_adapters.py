"""Generic L2/evaluation handlers using the local Hermes Nous proxy.

The handlers only build the existing JobQuest prompts, call the injected
completion source, and validate structured output. The default source is the
minimal Hermes proxy client; there is no provider-specific transport here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol

from .evaluation import (
    OVERALL_SUITABILITY,
    RECOMMENDATIONS,
    EvaluationError,
    derive_recommendation,
    matrix_lookup,
    validate_evaluation_payload,
)
from .llm_context import (
    LLMContextError,
    build_evaluation_prompt,
    build_l2_prompt,
    validate_structured_json,
)
from .llm_hermes import LLMProviderError, HermesProxyClient, HermesProxyConfig
from .llm_calls import LLMCallUncertain
from .screening import L1Result, ScreeningError, validate_l2_payload


class CompletionSource(Protocol):
    def complete(
        self,
        prompt: str,
        *,
        stage: str,
        purpose: str,
    ) -> Mapping[str, Any]:
        ...


@dataclass(frozen=True)
class HermesProxyHandlerContext:
    config: HermesProxyConfig
    manifest: str | Path
    candidate: Mapping[str, Any]
    preferences: Mapping[str, Any]
    resume_evidence: Mapping[str, Any] | None = None


def _loads_completion_object(completion: Mapping[str, Any]) -> dict[str, Any]:
    text = str(completion.get("content") or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMContextError(
            "Hermes proxy returned invalid JSON for the structured output"
        ) from exc
    if not isinstance(data, dict):
        raise LLMContextError("Hermes proxy structured output must be a JSON object")
    return data


def _with_usage_and_cost(
    data: dict[str, Any],
    completion: Mapping[str, Any],
) -> dict[str, Any]:
    data["cost"] = completion.get("cost")
    data["cost_known"] = bool(completion.get("cost_known"))
    usage = completion.get("usage")
    data["usage"] = dict(usage) if isinstance(usage, Mapping) else {}
    return data


def _repair_evaluation_matrix(
    data: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Recompute overall/recommendation from the approved matrix.

    Only an internally consistent dimension pair is repaired. Invalid dimension
    or outcome values are returned unchanged so the strict validator can reject
    them. The correction is recorded in evidence so the model output is not
    silently rewritten.
    """

    overall = str(data.get("overall_suitability") or "")
    recommendation = str(data.get("recommendation") or "")
    if overall not in OVERALL_SUITABILITY or recommendation not in RECOMMENDATIONS:
        return dict(data), None

    technical = str(data.get("technical_alignment") or "")
    experience = str(data.get("experience_eligibility") or "")
    barrier = data.get("mandatory_barrier") is True
    try:
        expected_overall = matrix_lookup(
            technical,
            experience,
            mandatory_barrier=barrier,
        )
        expected_recommendation = derive_recommendation(expected_overall)
    except EvaluationError:
        return dict(data), None

    if overall == expected_overall and recommendation == expected_recommendation:
        return dict(data), None

    correction = {
        "original_overall_suitability": overall,
        "original_recommendation": recommendation,
        "expected_overall_suitability": expected_overall,
        "expected_recommendation": expected_recommendation,
        "reason": (
            "Overall suitability and recommendation were recomputed from the "
            "approved matrix and the model's technical/experience dimensions."
        ),
    }
    corrected = dict(data)
    corrected["overall_suitability"] = expected_overall
    corrected["recommendation"] = expected_recommendation
    return corrected, correction


def _complete(
    source: CompletionSource,
    prompt: str,
    *,
    stage: str,
    purpose: str,
    error_type: type[Exception],
) -> Mapping[str, Any]:
    try:
        return source.complete(prompt, stage=stage, purpose=purpose)
    except LLMProviderError as exc:
        raise error_type(f"Hermes proxy request failed: {exc}") from exc
    except LLMCallUncertain:
        raise


def build_hermes_proxy_l2_handler(
    context: HermesProxyHandlerContext,
    *,
    provider: CompletionSource | None = None,
):
    """Build the pipeline's L2 handler signature: ``(opportunity, l1)``."""

    source = provider or HermesProxyClient(context.config)

    def handler(opportunity: Mapping[str, Any], l1: L1Result) -> dict[str, Any]:
        prompt = build_l2_prompt(
            manifest=context.manifest,
            candidate=context.candidate,
            preferences=context.preferences,
            opportunity=opportunity,
            l1=l1,
            resume_evidence=context.resume_evidence,
        )
        completion = _complete(
            source,
            prompt,
            stage="L2",
            purpose="contextual_screening",
            error_type=ScreeningError,
        )
        try:
            data = _with_usage_and_cost(
                _loads_completion_object(completion),
                completion,
            )
        except LLMContextError as exc:
            raise ScreeningError(f"Hermes proxy L2 output rejected: {exc}") from exc
        try:
            data = validate_structured_json(
                json.dumps(data, sort_keys=True),
                required_keys=(
                    "outcome",
                    "exclusion_rule_id",
                    "exclusion_reason_codes",
                    "evidence",
                ),
                allowed_values={
                    "outcome": {"RETAIN", "EXCLUDE", "DEFER", "NOT_EVALUATED"}
                },
            )
            validate_l2_payload(data, l1)
        except (LLMContextError, ScreeningError) as exc:
            raise ScreeningError(f"Hermes proxy L2 output rejected: {exc}") from exc
        return data

    return handler


def _reference_stage(stage: str) -> str:
    return "preliminary" if stage == "PRELIMINARY" else "final"


def build_hermes_proxy_evaluation_handler(
    context: HermesProxyHandlerContext,
    *,
    provider: CompletionSource | None = None,
):
    """Build the pipeline evaluation handler signature."""

    source = provider or HermesProxyClient(context.config)

    def handler(
        opportunity: Mapping[str, Any],
        *,
        stage: str,
        prior: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if stage not in {"PRELIMINARY", "FINAL"}:
            raise ValueError(f"invalid evaluation stage: {stage!r}")
        prompt = build_evaluation_prompt(
            manifest=context.manifest,
            stage=_reference_stage(stage),
            candidate=context.candidate,
            preferences=context.preferences,
            opportunity=opportunity,
            prior_evaluation=prior,
            resume_evidence=context.resume_evidence,
        )
        completion = _complete(
            source,
            prompt,
            stage=stage,
            purpose=(
                "final_evaluation" if stage == "FINAL" else "preliminary_evaluation"
            ),
            error_type=EvaluationError,
        )
        try:
            data = _loads_completion_object(completion)
        except LLMContextError as exc:
            raise EvaluationError(
                f"Hermes proxy evaluation output rejected: {exc}"
            ) from exc
        data, correction = _repair_evaluation_matrix(data)
        data = _with_usage_and_cost(data, completion)
        try:
            data = validate_evaluation_payload(
                data,
                stage=stage,
                allow_not_established=(stage == "PRELIMINARY"),
            )
        except EvaluationError as exc:
            raise EvaluationError(
                f"Hermes proxy evaluation output rejected: {exc}"
            ) from exc
        if correction is not None:
            data["evidence"]["model_output_correction"] = correction
        data["cost"] = completion.get("cost")
        data["cost_known"] = bool(completion.get("cost_known"))
        usage = completion.get("usage")
        data["usage"] = dict(usage) if isinstance(usage, Mapping) else {}
        return data

    return handler


def build_hermes_proxy_handlers(
    context: HermesProxyHandlerContext,
    *,
    provider: CompletionSource | None = None,
) -> tuple[object, object]:
    """Return ``(l2_handler, evaluation_handler)`` for the pipeline."""

    return (
        build_hermes_proxy_l2_handler(context, provider=provider),
        build_hermes_proxy_evaluation_handler(context, provider=provider),
    )
