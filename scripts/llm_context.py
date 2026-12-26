"""Deterministic prompt/context assembly and structured-output validation.

The module never calls an LLM. It assembles stage-specific context from the
validated reference pack and candidate/job inputs, applies size limits, and
validates that model output is JSON matching the allowed decision shape.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from .evaluation import MATRIX, RECOMMENDATION_BY_SUITABILITY
from .reference_pack import ReferencePack, build_reference_pack
from .screening import L2Result, L1Result, ScreeningError


MAX_CONTEXT_CHARS = 120_000
MAX_JOB_DESCRIPTION_CHARS = 30_000
MAX_RESUME_CONTEXT_CHARS = 40_000


class LLMContextError(ValueError):
    """Raised when context or model output violates the frozen contract."""


def _json_compact(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _reference_packet(manifest: str | Path, stage: str, root: str | Path | None) -> ReferencePack:
    pack = build_reference_pack(manifest, stage, root=root)
    if not pack.validated():
        raise LLMContextError(
            "reference pack failed closed: " + "; ".join(pack.errors)
        )
    return pack


def _resume_evidence_section(
    resume_evidence: Mapping[str, Any] | None,
) -> str:
    if resume_evidence is None:
        return (
            "## Resume evidence\n\n"
            "- No resume evidence was provided for this run.\n"
            "- The structured candidate profile is not a resume and must not "
            "be treated as resume-only evidence."
        )
    if resume_evidence.get("status") != "AVAILABLE":
        error = resume_evidence.get("error") or {}
        return (
            "## Resume evidence status\n\n"
            f"- Resume document access failed: "
            f"{error.get('status', 'UNAVAILABLE')}: "
            f"{error.get('message', 'unknown error')}\n"
            "- The structured candidate profile is not a resume and must not "
            "be treated as resume-only evidence. Do not infer resume-only "
            "experience, accomplishments, or document formatting from the "
            "profile."
        )
    evidence = resume_evidence.get("evidence") or {}
    identity = evidence.get("identity") or {}
    structure = evidence.get("structure") or {}
    text = str(evidence.get("text") or "")
    truncated = len(text) > MAX_RESUME_CONTEXT_CHARS
    visible_text = text[:MAX_RESUME_CONTEXT_CHARS]
    return (
        "## Resume evidence (actual document)\n\n"
        f"- Status: {evidence.get('status', 'EXTRACTED')}\n"
        f"- Source: {identity.get('provider', 'unknown')}:"
        f"{identity.get('file_id', 'unknown')} "
        f"({identity.get('name') or 'unnamed'}; "
        f"{identity.get('mime_type') or 'unknown'}; "
        f"version={identity.get('version') or 'unknown'}; "
        f"modified={identity.get('modified_time') or 'unknown'}; "
        f"sha256={identity.get('sha256') or 'unavailable'})\n"
        f"- Extraction: {evidence.get('extractor', 'unknown')} at "
        f"{evidence.get('extracted_at') or 'unknown'}; "
        f"format={evidence.get('input_format', 'UNKNOWN')}; "
        f"source_type={evidence.get('source_type', 'UNKNOWN')}; "
        f"chars={evidence.get('char_count', len(text))}; "
        f"lines={evidence.get('line_count', len(text.splitlines()))}\n"
        f"- Structure: pages={structure.get('page_count')}; "
        f"paragraphs={structure.get('paragraph_count')}; "
        f"headings={structure.get('heading_count')}; "
        f"tables={structure.get('table_count')}; "
        f"sections={structure.get('section_count')}; "
        f"images={structure.get('image_count')}\n"
        f"- Cache key: {evidence.get('cache_key') or 'none'}\n"
        f"- Warnings: {', '.join(evidence.get('warnings') or []) or 'none'}\n"
        f"- Errors: {', '.join(evidence.get('errors') or []) or 'none'}\n\n"
        "### Resume text"
        + (" (truncated)" if truncated else "")
        + "\n\n"
        f"{visible_text}"
    )


def build_context(
    *,
    manifest: str | Path,
    stage: str,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    opportunity: Mapping[str, Any],
    evaluation: Mapping[str, Any] | None = None,
    root: str | Path | None = None,
    resume_evidence: Mapping[str, Any] | None = None,
) -> str:
    pack = _reference_packet(manifest, stage, root)

    job_text = (
        f"Title: {opportunity.get('job_title', '')}\n"
        f"Company: {opportunity.get('company', '')}\n"
        f"Location: {opportunity.get('location', '')}\n"
        f"Work mode: {opportunity.get('work_mode', '')}\n"
        f"Employment type: {opportunity.get('employment_type', '')}\n"
        f"Experience required: {opportunity.get('experience_required', '')}\n"
        f"Key skills: {', '.join(opportunity.get('key_skills') or [])}\n"
        f"Salary: {opportunity.get('salary', '')}\n"
        f"URL: {opportunity.get('canonical_url') or opportunity.get('job_url', '')}\n"
        f"Description:\n{opportunity.get('description', '')}"
    )[:MAX_JOB_DESCRIPTION_CHARS]

    candidate_text = _json_compact(candidate)
    preferences_text = _json_compact(preferences)
    evaluation_text = _json_compact(evaluation or {})

    parts = [
        f"# JobQuest {stage.upper()} context",
        "",
        "## Reference material",
        pack.packet,
        "",
        "## Candidate profile",
        candidate_text[:MAX_CONTEXT_CHARS],
        "",
        "## Resume evidence",
        _resume_evidence_section(resume_evidence),
        "",
        "## Preferences and policy",
        preferences_text[:MAX_CONTEXT_CHARS],
        "",
        "## Opportunity",
        job_text,
        "",
        "## Existing evaluation",
        evaluation_text[:MAX_CONTEXT_CHARS],
        "",
    ]
    return "\n".join(parts)


def build_l2_prompt(
    *,
    manifest: str | Path,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    opportunity: Mapping[str, Any],
    l1: L1Result,
    root: str | Path | None = None,
    resume_evidence: Mapping[str, Any] | None = None,
) -> str:
    context = build_context(
        manifest=manifest,
        stage="l2",
        candidate=candidate,
        preferences=preferences,
        opportunity=opportunity,
        evaluation={
            "l1": l1.to_dict(),
        },
        root=root,
        resume_evidence=resume_evidence,
    )
    return (
        context
        + "\n\n## L2 task\n"
        + "Return one JSON object with exactly these keys:\n"
        + '{"outcome":"RETAIN|EXCLUDE|DEFER|NOT_EVALUATED",'
        + '"exclusion_rule_id":"",'
        + '"exclusion_reason_codes":[],'
        + '"evidence":{},'
        + '"model":"",'
        + '"prompt_version":"",'
        + '"input_hash":"",'
        + '"output_hash":""}\n'
        + "EXCLUDE only when a configured exclusion-eligible requirement is "
        + "conclusively unmet. Otherwise use RETAIN or DEFER. Never invent "
        + "mandatory requirements or exclusion criteria."
    )


def _evaluation_matrix_text() -> str:
    """Render the approved 4x4 matrix and fixed recommendation map."""

    categories = ("Strong", "Moderate", "Weak", "Insufficient Evidence")
    header = (
        "| Technical \\ Experience | Strong | Moderate | Weak | "
        "Insufficient Evidence |"
    )
    separator = "|---|---|---|---|---|"
    rows = [
        f"| {technical} | "
        + " | ".join(
            MATRIX[(technical, experience)] for experience in categories
        )
        + " |"
        for technical in categories
    ]
    recommendation_rows = [
        "| Overall Suitability | Recommendation |",
        "|---|---|",
    ]
    for suitability, recommendation in RECOMMENDATION_BY_SUITABILITY.items():
        recommendation_rows.append(f"| {suitability} | {recommendation} |")
    return "\n".join([header, separator, *rows, "", *recommendation_rows])


def build_evaluation_prompt(
    *,
    manifest: str | Path,
    stage: str,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    opportunity: Mapping[str, Any],
    prior_evaluation: Mapping[str, Any] | None = None,
    root: str | Path | None = None,
    resume_evidence: Mapping[str, Any] | None = None,
) -> str:
    context = build_context(
        manifest=manifest,
        stage=stage,
        candidate=candidate,
        preferences=preferences,
        opportunity=opportunity,
        evaluation=prior_evaluation,
        root=root,
        resume_evidence=resume_evidence,
    )
    return (
        context
        + "\n\n## Evaluation task\n"
        + "Return one JSON object with exactly these keys:\n"
        + '{"technical_alignment":"Strong|Moderate|Weak|Insufficient Evidence",'
        + '"experience_eligibility":"Strong|Moderate|Weak|Insufficient Evidence",'
        + '"overall_suitability":"Strong Match|Potential Match|Weak Match|Insufficient Evidence|Not Suitable",'
        + '"recommendation":"Recommended|Further Review|Not Recommended|Not Established",'
        + '"confidence":"High|Medium|Low",'
        + '"experience_flexibility":"Confirmed Flexible|Potentially Flexible|Not Established",'
        + '"employer_attribution":"Direct employer|Recruitment agency|Job-board publisher|End client|Unknown",'
        + '"mandatory_barrier":false,'
        + '"barrier_evidence":{},'
        + '"barrier_confidence":"",'
        + '"reason_codes":[],'
        + '"missing_information":[],'
        + '"evidence":{}}\n'
        + _evaluation_matrix_text()
        + "\nDerive overall_suitability exactly from the matrix. Derive "
        "recommendation from the fixed recommendation map. Do not use a "
        "different cell or invent an outcome.\n"
        + "Populate missing_information only with specific information gaps "
        + "supported by supplied resume, listing, research, or verification "
        + "evidence; do not infer technical gaps from unavailable sources.\n"
        + "A Not Suitable overall result is allowed "
        + "only with a genuine mandatory barrier and barrier evidence. "
        + "Do not use prohibited automatic exclusion reasons."
    )


def validate_structured_json(
    text: str,
    *,
    required_keys: Sequence[str],
    allowed_values: Mapping[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Parse and minimally validate a JSON object returned by a model."""

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMContextError(f"model output is not valid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise LLMContextError("model output must be a JSON object")

    missing = [key for key in required_keys if key not in data]
    if missing:
        raise LLMContextError(f"model output missing keys: {missing}")

    if allowed_values:
        for key, allowed in allowed_values.items():
            value = data.get(key)
            if value not in allowed:
                raise LLMContextError(
                    f"model output invalid {key}: {value!r}; "
                    f"expected one of {sorted(allowed)}"
                )

    return data


def validate_l2_model_output(
    text: str,
    *,
    l1: L1Result,
    prompt_version: str = "1",
) -> L2Result:
    """Validate model output through the L2 screening validator."""

    from .screening import validate_l2_payload

    data = validate_structured_json(
        text,
        required_keys=(
            "outcome",
            "exclusion_rule_id",
            "exclusion_reason_codes",
            "evidence",
        ),
        allowed_values={"outcome": {"RETAIN", "EXCLUDE", "DEFER", "NOT_EVALUATED"}},
    )
    data.setdefault("prompt_version", prompt_version)
    data.setdefault("model", "")
    data.setdefault("input_hash", "")
    data.setdefault("output_hash", "")
    try:
        return validate_l2_payload(data, l1=l1)
    except ScreeningError as exc:
        raise LLMContextError(str(exc)) from exc
