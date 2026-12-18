"""JobQuest native Hermes integration plugin.

The plugin uses Hermes-owned ``ctx.llm`` for L2 and evaluation completions and
delegates all orchestration, validation, persistence and recovery to the
existing JobQuest runner. It does not select providers, models, fallback routes
or retry policy, and it exposes no database/Sheets/Gmail operation.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

_PROJECT_ROOT = Path(
    os.environ.get("JOBQUEST_PLUGIN_ROOT", Path(__file__).resolve().parents[2])
).resolve()
if not (_PROJECT_ROOT / "scripts" / "pipeline.py").exists():
    raise RuntimeError(
        "JobQuest plugin root not found; set JOBQUEST_PLUGIN_ROOT to the "
        "JobQuest repository root."
    )
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# Heavy JobQuest imports are deliberately deferred until a handler runs.  This
# keeps plugin registration/validation independent of the project's runtime
# dependencies; the manifest still declares them for the plugin environment.
from .schemas import (  # noqa: E402
    EVALUATION_OUTPUT_SCHEMA,
    JOBQUEST_RUN,
    L2_OUTPUT_SCHEMA,
)

CANDIDATE_PATH = _PROJECT_ROOT / "config/local/candidate.yaml"
PREFERENCES_PATH = _PROJECT_ROOT / "config/local/preferences.yaml"
MANIFEST_PATH = _PROJECT_ROOT / "references/manifest.yaml"

_TOOL_FIELDS = {
    "run_id",
    "raw_listings",
    "l1_rules",
    "research",
    "verification_attempts",
    "optional_verification_opportunities",
    "default_research",
    "default_verification_attempts",
}

_INVALID_L2 = {"outcome": "INVALID", "evidence": {}}
_INVALID_EVALUATION = {
    "technical_alignment": "Invalid",
    "experience_eligibility": "Invalid",
    "overall_suitability": "Invalid",
    "recommendation": "Invalid",
    "confidence": "Invalid",
    "experience_flexibility": "Invalid",
    "employer_attribution": "Invalid",
    "mandatory_barrier": False,
    "reason_codes": [],
    "evidence": {},
}


def _read_yaml(path: Path, label: str) -> dict[str, Any]:
    try:
        import yaml

        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"unable to read {label} at {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"{label} at {path} must be a mapping")
    return value


def _runtime_config() -> tuple[dict[str, Any], dict[str, Any], Path]:
    candidate_path = Path(CANDIDATE_PATH)
    preferences_path = Path(PREFERENCES_PATH)
    manifest_path = Path(MANIFEST_PATH)
    for path, label in (
        (candidate_path, "candidate profile"),
        (preferences_path, "preferences"),
        (manifest_path, "reference manifest"),
    ):
        if not path.exists():
            raise RuntimeError(f"missing {label}: {path}")
    candidate = _read_yaml(candidate_path, "candidate profile")
    preferences = _read_yaml(preferences_path, "preferences")
    return candidate, preferences, manifest_path


def _build_dependencies() -> tuple[Any, Any]:
    from scripts.jobquest_run import build_dependencies

    return build_dependencies()


def _run_pipeline(**kwargs: Any) -> Any:
    from scripts.pipeline import run_pipeline

    return run_pipeline(**kwargs)


def _structured(
    llm: Any,
    *,
    task: str,
    prompt: str,
    schema: Mapping[str, Any],
    schema_name: str,
    invalid: Mapping[str, Any],
) -> Mapping[str, Any]:
    try:
        result = llm.complete_structured(
            instructions=prompt,
            input=[
                {
                    "type": "text",
                    "text": (
                        "Return one JSON object matching the supplied schema. "
                        "Do not include prose, markdown fences or commentary."
                    ),
                }
            ],
            json_schema=schema,
            schema_name=schema_name,
            task=task,
        )
    except ValueError:
        # A schema/parse violation is an invalid model output, not a provider
        # or transport failure. The pipeline applies the L2 correction path.
        return dict(invalid)
    parsed = getattr(result, "parsed", None)
    if not isinstance(parsed, dict):
        return dict(invalid)
    return parsed


def _make_l2_handler(llm: Any):
    def handler(opportunity: Mapping[str, Any], l1: Any) -> Mapping[str, Any]:
        from scripts.llm_context import build_l2_prompt
        from scripts.resume_access import discovery_resume_context

        candidate, preferences, manifest = _runtime_config()
        prompt = build_l2_prompt(
            manifest=manifest,
            candidate=candidate,
            preferences=preferences,
            opportunity=opportunity,
            l1=l1,
            resume_evidence=discovery_resume_context(candidate),
        )
        return _structured(
            llm,
            task="jobquest_l2",
            prompt=prompt,
            schema=L2_OUTPUT_SCHEMA,
            schema_name="jobquest_l2_output",
            invalid=_INVALID_L2,
        )

    return handler


def _make_evaluation_handler(llm: Any):
    def handler(
        opportunity: Mapping[str, Any],
        *,
        stage: str,
        prior: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        if stage not in {"PRELIMINARY", "FINAL"}:
            raise ValueError(f"invalid evaluation stage: {stage!r}")
        from scripts.llm_context import build_evaluation_prompt
        from scripts.resume_access import discovery_resume_context

        candidate, preferences, manifest = _runtime_config()
        reference_stage = "preliminary" if stage == "PRELIMINARY" else "final"
        prompt = build_evaluation_prompt(
            manifest=manifest,
            stage=reference_stage,
            candidate=candidate,
            preferences=preferences,
            opportunity=opportunity,
            prior_evaluation=prior,
            resume_evidence=discovery_resume_context(candidate),
        )
        return _structured(
            llm,
            task="jobquest_evaluation",
            prompt=prompt,
            schema=EVALUATION_OUTPUT_SCHEMA,
            schema_name="jobquest_evaluation_output",
            invalid=_INVALID_EVALUATION,
        )

    return handler


def _make_l2_correction_handler(llm: Any):
    def handler(
        opportunity: Mapping[str, Any],
        l1: Any,
        reason: str,
    ) -> Mapping[str, Any]:
        from scripts.llm_context import build_l2_prompt
        from scripts.resume_access import discovery_resume_context

        candidate, preferences, manifest = _runtime_config()
        prompt = build_l2_prompt(
            manifest=manifest,
            candidate=candidate,
            preferences=preferences,
            opportunity=opportunity,
            l1=l1,
            resume_evidence=discovery_resume_context(candidate),
        )
        prompt += (
            "\n\n## Correction\n"
            "The previous L2 output was rejected: "
            + str(reason)
            + "\nReturn a corrected JSON object that satisfies the contract."
        )
        return _structured(
            llm,
            task="jobquest_l2",
            prompt=prompt,
            schema=L2_OUTPUT_SCHEMA,
            schema_name="jobquest_l2_output",
            invalid=_INVALID_L2,
        )

    return handler


def _validate_tool_input(args: Any) -> None:
    if not isinstance(args, Mapping):
        raise ValueError("tool arguments must be an object")
    unknown = set(args) - _TOOL_FIELDS
    if unknown:
        raise ValueError(
            "unknown tool field(s): " + ", ".join(sorted(unknown))
        )
    run_id = args.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip() or len(run_id) > 128:
        raise ValueError("run_id must be a non-empty string of at most 128 characters")
    raw_listings = args.get("raw_listings")
    if not isinstance(raw_listings, list) or not raw_listings:
        raise ValueError("raw_listings must be a non-empty array")
    for index, raw in enumerate(raw_listings):
        if not isinstance(raw, Mapping) or not raw:
            raise ValueError(f"raw_listings[{index}] must be a non-empty object")
    if "l1_rules" in args:
        if not isinstance(args["l1_rules"], list) or not all(
            isinstance(rule, Mapping) for rule in args["l1_rules"]
        ):
            raise ValueError("l1_rules must be an array of objects")
    if "research" in args and not isinstance(args["research"], Mapping):
        raise ValueError("research must be an object")
    if "verification_attempts" in args and not isinstance(
        args["verification_attempts"], Mapping
    ):
        raise ValueError("verification_attempts must be an object")
    if "optional_verification_opportunities" in args:
        value = args["optional_verification_opportunities"]
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            raise ValueError(
                "optional_verification_opportunities must be an array of strings"
            )
    if "default_research" in args and not isinstance(args["default_research"], Mapping):
        raise ValueError("default_research must be an object")
    if "default_verification_attempts" in args:
        value = args["default_verification_attempts"]
        if not isinstance(value, list) or not all(
            isinstance(item, Mapping) for item in value
        ):
            raise ValueError(
                "default_verification_attempts must be an array of objects"
            )


def _execute_tool_request(
    args: Mapping[str, Any],
    l2_handler: Any,
    evaluation_handler: Any,
    l2_correction_handler: Any,
) -> dict[str, Any]:
    candidate, preferences, manifest = _runtime_config()
    _, dependencies = _build_dependencies()
    dependencies = replace(
        dependencies,
        l2_handler=l2_handler,
        evaluation_handler=evaluation_handler,
        l2_correction_handler=l2_correction_handler,
        research=dict(args.get("research") or {}),
        verification_attempts=args.get("verification_attempts") or {},
        default_research=args.get("default_research"),
        default_verification_attempts=tuple(
            args.get("default_verification_attempts") or ()
        ),
        optional_verification_opportunities=set(
            args.get("optional_verification_opportunities") or ()
        ),
    )
    result = _run_pipeline(
        run_id=args["run_id"],
        raw_listings=list(args["raw_listings"]),
        candidate=candidate,
        preferences=preferences,
        manifest=manifest,
        dependencies=dependencies,
        l2_handler=l2_handler,
        evaluation_handler=evaluation_handler,
        allow_offline_handlers=False,
    )
    return result.to_dict()


def _make_tool_handler(
    llm: Any,
    l2_handler: Any,
    evaluation_handler: Any,
    l2_correction_handler: Any,
):
    def handler(args: Any, **kwargs: Any) -> str:
        try:
            _validate_tool_input(args)
            result = _execute_tool_request(
                args,
                l2_handler,
                evaluation_handler,
                l2_correction_handler,
            )
            result_dict = dict(result)
            return json.dumps(
                {
                    "ok": True,
                    "status": result_dict.get("status"),
                    "result": result_dict,
                },
                ensure_ascii=False,
                default=str,
            )
        except ValueError as exc:
            return json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "INVALID_ARGUMENT",
                        "message": str(exc),
                    },
                },
                ensure_ascii=False,
                default=str,
            )
        except Exception as exc:
            return json.dumps(
                {
                    "ok": False,
                    "error": {
                        "code": "PLUGIN_ERROR",
                        "message": str(exc),
                    },
                },
                ensure_ascii=False,
                default=str,
            )

    return handler


def register(ctx: Any) -> None:
    """Register the two auxiliary tasks and the single validated tool."""

    llm = ctx.llm
    l2_handler = _make_l2_handler(llm)
    evaluation_handler = _make_evaluation_handler(llm)
    correction_handler = _make_l2_correction_handler(llm)

    ctx.register_auxiliary_task(
        "jobquest_l2",
        display_name="JobQuest L2",
        description="Contextual screening for one L1-passed opportunity.",
    )
    ctx.register_auxiliary_task(
        "jobquest_evaluation",
        display_name="JobQuest Evaluation",
        description="Preliminary and final candidate evaluation.",
    )
    ctx.register_tool(
        name="jobquest_run",
        toolset="jobquest",
        schema=JOBQUEST_RUN,
        handler=_make_tool_handler(
            llm,
            l2_handler,
            evaluation_handler,
            correction_handler,
        ),
    )
