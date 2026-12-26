#!/usr/bin/env python3
"""Independently callable, read-only Level 1 Resume Intelligence integration.

The component connects existing JobQuest inputs to the isolated Resume
Intelligence core:

* candidate/preferences YAML files (the approved JobQuest profile format);
* actual resume content loaded through the shared `resume_access` capability
  from a configured local DOCX/text-based PDF/plain-text file (local is
  canonical) or an opt-in Google Drive/Docs legacy source via the existing
  Hermes Google Workspace interface; the structured profile is supplementary
  context, never substitute evidence;
* evaluated opportunities, either from an explicit JSON file or from the
  current/final evaluations stored in an existing JobQuest run checkpoint.
* current assessment results (including Employer Intelligence context) when
  the run has not produced finalized checkpoint evaluations, for runs that
  were completed with information-gated assessments.

It does not run discovery, market research, the full pipeline, or any reporting
workflow.  All reasoning and model execution are supplied by Hermes through a
completion source; the component has no default proxy, broker or model.  If
resume access is unavailable, the command fails closed and does not fall back
to profile-only evidence.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

try:  # imported as part of the package
    from scripts import resume_intelligence_core as core
    from scripts.opportunity_repository import (
        JsonOpportunityRepository,
        PostgresOpportunityRepository,
    )
    from scripts.resume_access import (
        DEFAULT_CACHE_DIR,
        ExtractionResult,
        ResumeAccessError,
        explicit_text_result,
        load_resume_evidence,
        load_resume_file,
    )
    from scripts.resume_intelligence_research import (
        ResearchBrief,
        ResearchError,
        enforce_research_brief_domains,
        load_research_brief,
        research_brief_to_dict,
        research_status_summary,
        research_to_market_requirements,
        validate_research_brief,
    )
    from scripts.run_checkpoint import (
        JsonRunCheckpointRepository,
        PostgresRunCheckpointRepository,
    )
except ImportError:  # direct script execution: python scripts/...
    from scripts import resume_intelligence_core as core
    from scripts.opportunity_repository import (
        JsonOpportunityRepository,
        PostgresOpportunityRepository,
    )
    from scripts.resume_access import (
        DEFAULT_CACHE_DIR,
        ExtractionResult,
        ResumeAccessError,
        explicit_text_result,
        load_resume_evidence,
        load_resume_file,
    )
    from scripts.resume_intelligence_research import (
        ResearchBrief,
        ResearchError,
        enforce_research_brief_domains,
        load_research_brief,
        research_brief_to_dict,
        research_status_summary,
        research_to_market_requirements,
        validate_research_brief,
    )
    from scripts.run_checkpoint import (
        JsonRunCheckpointRepository,
        PostgresRunCheckpointRepository,
    )


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = PROJECT_ROOT / ".jobquest"
DEFAULT_PREFERENCES = PROJECT_ROOT / "config" / "local" / "preferences.yaml"


class ResumeIntelligenceError(ValueError):
    """Invalid or unavailable input for the Resume Intelligence component."""


def _load_yaml_mapping(path: Path, label: str) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ResumeIntelligenceError(f"unable to read {label} {path}: {exc}") from exc
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ResumeIntelligenceError(f"invalid YAML in {label} {path}: {exc}") from exc
    if not isinstance(data, Mapping):
        raise ResumeIntelligenceError(f"{label} must contain a YAML mapping: {path}")
    return dict(data)


def _candidate_section(candidate: Mapping[str, Any]) -> Mapping[str, Any]:
    wrapped = candidate.get("candidate")
    return wrapped if isinstance(wrapped, Mapping) else candidate


def _string_list(value: Any, label: str) -> list[str]:
    if not isinstance(value, list):
        raise ResumeIntelligenceError(f"{label} must be an array")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ResumeIntelligenceError(f"{label} must contain non-empty strings")
        cleaned = " ".join(item.strip().split())
        if cleaned not in result:
            result.append(cleaned)
    return result


def _normalise_opportunities(
    opportunities: Sequence[Mapping[str, Any]] | None,
    source_label: str,
) -> tuple[dict[str, Any], ...]:
    if opportunities is None:
        raise ResumeIntelligenceError("at least one evaluated opportunity is required")
    if isinstance(opportunities, (str, bytes, Mapping)):
        raise ResumeIntelligenceError("opportunities must be an array of job descriptions")
    try:
        items = list(opportunities)
    except TypeError as exc:
        raise ResumeIntelligenceError("opportunities must be an array of job descriptions") from exc
    if not items:
        raise ResumeIntelligenceError("at least one evaluated opportunity is required")

    normalised: list[dict[str, Any]] = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, Mapping):
            raise ResumeIntelligenceError(f"opportunities[{index - 1}] must be an object")
        title = item.get("job_title") or item.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ResumeIntelligenceError(
                f"opportunities[{index - 1}].job_title (or title) is required"
            )
        requirements = item.get("requirements")
        description = item.get("description")
        has_requirements = (
            isinstance(requirements, list)
            and any(isinstance(item, str) and item.strip() for item in requirements)
        )
        has_description = isinstance(description, str) and bool(description.strip())
        if not has_requirements and not has_description:
            raise ResumeIntelligenceError(
                f"opportunities[{index - 1}] must provide requirements or a description"
            )
        record = dict(item)
        record["job_title"] = " ".join(title.strip().split())
        normalised.append(record)
    return tuple(normalised)


def load_opportunities_json(path: Path) -> tuple[dict[str, Any], ...]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ResumeIntelligenceError(f"unable to read opportunities {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ResumeIntelligenceError(f"invalid JSON in opportunities {path}: {exc}") from exc
    if isinstance(data, Mapping) and "opportunities" in data:
        data = data["opportunities"]
    if not isinstance(data, list):
        raise ResumeIntelligenceError(
            f"opportunities {path} must contain a JSON array or an 'opportunities' array"
        )
    return _normalise_opportunities(data, f"opportunities file {path}")


def _current_final_evaluations(
    checkpoint: Mapping[str, Any],
) -> list[dict[str, Any]]:
    evaluations = checkpoint.get("evaluations")
    if not isinstance(evaluations, list):
        raise ResumeIntelligenceError("run checkpoint does not contain an evaluations array")
    selected: dict[str, dict[str, Any]] = {}
    for index, evaluation in enumerate(evaluations, 1):
        if not isinstance(evaluation, Mapping):
            raise ResumeIntelligenceError(
                f"checkpoint evaluations[{index - 1}] must be an object"
            )
        if evaluation.get("is_current") is False:
            continue
        if evaluation.get("is_final") is False:
            continue
        if evaluation.get("finalization_status") != "FINALIZED":
            continue
        if evaluation.get("stage") not in {"FINAL", "PRELIMINARY"}:
            continue
        opportunity_id = str(evaluation.get("opportunity_id") or "").strip()
        if not opportunity_id:
            raise ResumeIntelligenceError(
                f"checkpoint evaluations[{index - 1}] is missing opportunity_id"
            )
        version = evaluation.get("version")
        if not isinstance(version, int) or isinstance(version, bool):
            raise ResumeIntelligenceError(
                f"checkpoint evaluations[{index - 1}].version must be an integer"
            )
        previous = selected.get(opportunity_id)
        if previous is None or version >= int(previous.get("version", 0)):
            selected[opportunity_id] = dict(evaluation)
    if not selected:
        raise ResumeIntelligenceError(
            "run checkpoint has no current/final finalized evaluation"
        )
    return [selected[opportunity_id] for opportunity_id in sorted(selected)]


def _repository_opportunities(
    opportunities: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for opportunity in opportunities:
        opportunity_id = str(opportunity.get("opportunity_id") or "").strip()
        if not opportunity_id:
            raise ResumeIntelligenceError("opportunity repository contains an opportunity without opportunity_id")
        result[opportunity_id] = dict(opportunity)
    return result


def _resolve_data_dir(data_dir: Path | str | None) -> Path:
    path = Path(data_dir).expanduser() if data_dir is not None else DEFAULT_DATA_DIR
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def load_evaluated_opportunities(
    *,
    run_id: str,
    data_dir: Path | str | None = None,
    postgres: bool = False,
) -> tuple[dict[str, Any], ...]:
    """Load only current/final opportunities recorded in an existing run.

    The run checkpoint supplies the evaluated opportunity IDs and versions; the
    opportunity repository supplies the job descriptions.  No discovery or
    fresh research is performed.
    """

    run_id = str(run_id or "").strip()
    if not run_id:
        raise ResumeIntelligenceError("run_id is required")

    if postgres:
        try:
            from scripts.jobquest_db import close, connect, load_database_settings
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise ResumeIntelligenceError(f"database support is unavailable: {exc}") from exc
        connection = None
        try:
            connection = connect(load_database_settings())
            checkpoint = PostgresRunCheckpointRepository(connection).get(run_id)
            repository = PostgresOpportunityRepository(connection)
            opportunities = repository.list_opportunities()
        except Exception as exc:
            raise ResumeIntelligenceError(f"unable to read run {run_id}: {exc}") from exc
        finally:
            if connection is not None:
                close(connection)
    else:
        data = _resolve_data_dir(data_dir)
        checkpoint_path = data / "checkpoint.json"
        opportunities_path = data / "opportunities.json"
        if not checkpoint_path.is_file():
            raise ResumeIntelligenceError(f"run checkpoint not found: {checkpoint_path}")
        if not opportunities_path.is_file():
            raise ResumeIntelligenceError(f"opportunity repository not found: {opportunities_path}")
        checkpoint = JsonRunCheckpointRepository(checkpoint_path).get(run_id)
        if checkpoint is None:
            raise ResumeIntelligenceError(f"run_id not found in checkpoint: {run_id}")
        opportunities = JsonOpportunityRepository(opportunities_path).list_opportunities()

    if not isinstance(checkpoint, Mapping):
        raise ResumeIntelligenceError(f"run checkpoint for {run_id} is not an object")
    selected = _current_final_evaluations(checkpoint)
    by_id = _repository_opportunities(opportunities)
    missing = sorted({evaluation["opportunity_id"] for evaluation in selected} - set(by_id))
    if missing:
        raise ResumeIntelligenceError(
            "run checkpoint references missing opportunities: " + ", ".join(missing)
        )
    return tuple(by_id[evaluation["opportunity_id"]] for evaluation in selected)


def _career_decision_support_module():
    try:
        from scripts import career_decision_support as module
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ResumeIntelligenceError(
            f"Career Decision Support support is unavailable: {exc}"
        ) from exc
    return module


def _requirement_texts(value: Any) -> list[str]:
    """Extract requirement text from strings or structured requirement records."""

    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        if isinstance(item, str):
            text = " ".join(item.split())
            if text:
                result.append(text)
        elif isinstance(item, Mapping) and isinstance(item.get("requirement"), str):
            text = " ".join(item["requirement"].split())
            if text:
                result.append(text)
    return result


def _opportunities_from_career_report(
    report: Mapping[str, Any],
) -> tuple[dict[str, Any], ...]:
    """Map a Career Decision Support report to Resume Intelligence opportunities.

    The CDS report is treated as evidence context, not as a new assessment or
    suitability result.  Its assessment and Employer Intelligence blocks are
    preserved alongside the job requirements so Resume Intelligence can reuse
    them without rebuilding either capability.
    """

    items = report.get("opportunities")
    if not isinstance(items, list) or not items:
        raise ResumeIntelligenceError(
            "Career Decision Support report has no opportunities"
        )
    result: list[dict[str, Any]] = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, Mapping):
            raise ResumeIntelligenceError(
                f"Career Decision Support report opportunities[{index - 1}] "
                "must be an object"
            )
        opportunity = item.get("opportunity")
        if not isinstance(opportunity, Mapping):
            raise ResumeIntelligenceError(
                f"Career Decision Support report opportunities[{index - 1}] "
                "is missing its opportunity object"
            )
        record = dict(opportunity)
        record.setdefault(
            "opportunity_id", str(item.get("opportunity_id") or "")
        )
        assessment = item.get("assessment")
        assessment_block = assessment if isinstance(assessment, Mapping) else {}
        requirements = _requirement_texts(assessment_block.get("requirements"))
        description = str(opportunity.get("description") or "").strip()
        if not description:
            description = " ".join(
                str(
                    assessment_block.get("job_description_snippet")
                    or assessment_block.get("description")
                    or ""
                ).split()
            )
        if requirements:
            record["requirements"] = requirements
        if description:
            record["description"] = description
        record["assessment"] = {
            "assessment_id": assessment_block.get("assessment_id"),
            "assessment_status": assessment_block.get("assessment_status"),
            "assessment_outcome": assessment_block.get("assessment_outcome"),
            "assessed_at": assessment_block.get("assessed_at"),
            "assessment_input_sha256": assessment_block.get(
                "assessment_input_sha256"
            ),
            "prompt_version": assessment_block.get("prompt_version"),
            "model": assessment_block.get("model"),
            "uncertainty": assessment_block.get("uncertainty"),
            "recommendation": assessment_block.get("recommendation"),
            "professional_vs_project": assessment_block.get(
                "professional_vs_project"
            ),
            "alternative_experience_acceptance": assessment_block.get(
                "alternative_experience_acceptance"
            ),
            "employer_flexibility": assessment_block.get(
                "employer_flexibility"
            ),
            "missing_information": list(item.get("missing_information") or []),
            "decision_conditions": list(
                item.get("decision_conditions") or []
            ),
            "trade_offs": list(item.get("trade_offs") or []),
            "candidate_evidence_gaps": list(
                assessment_block.get("candidate_evidence_gaps") or []
            ),
            "candidate_strengths": list(
                assessment_block.get("candidate_strengths") or []
            ),
            "requirements": assessment_block.get("requirements") or [],
        }
        employer = item.get("employer_intelligence")
        record["employer_intelligence"] = {
            "available": bool(employer.get("available"))
            if isinstance(employer, Mapping)
            else False,
            "primary": employer.get("primary")
            if isinstance(employer, Mapping)
            else None,
            "links": list(employer.get("links") or [])
            if isinstance(employer, Mapping)
            else [],
        }
        decision = assessment_block.get("decision") or item.get("decision")
        record["decision"] = dict(decision) if isinstance(decision, Mapping) else {}
        record["l1"] = assessment_block.get("l1")
        record["l2"] = assessment_block.get("l2")
        record["source_type"] = "job_description"
        result.append(record)
    return tuple(result)


def _load_career_evidence(run_id: str) -> Mapping[str, Any]:
    """Load the same persisted evidence Career Decision Support uses.

    The PostgreSQL connection is opened read-only.  This helper is intentionally
    separate from the CDS report renderer so Resume Intelligence can reuse the
    loader and builder without changing assessment outcomes or rebuilding
    Employer Intelligence.
    """

    try:
        from scripts import career_decision_support as cds
        from scripts.jobquest_db import close, connect, load_database_settings
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise ResumeIntelligenceError(
            f"Career Decision Support persistence is unavailable: {exc}"
        ) from exc
    connection = None
    try:
        connection = connect(load_database_settings())
        connection.read_only = True
        return cds._load_evidence(connection, run_id, None)
    except Exception as exc:
        raise ResumeIntelligenceError(
            f"unable to load current assessments for run {run_id}: {exc}"
        ) from exc
    finally:
        if connection is not None:
            close(connection)


def load_run_assessed_opportunities(
    *,
    run_id: str,
    data_dir: Path | str | None = None,
    postgres: bool = False,
) -> tuple[dict[str, Any], ...]:
    """Load current assessment results for a run without finalized evaluations.

    Runs that completed with information-gated assessments can have current
    ASSESSED INSUFFICIENT_INFORMATION rows and screening decisions while their
    checkpoint contains no FINAL evaluation.  Existing Resume Intelligence only
    accepted finalized checkpoint evaluations, so this loader reuses the Career
    Decision Support evidence path and preserves the assessment/EI context.

    ``data_dir`` is accepted for interface symmetry but only the PostgreSQL
    persistence path is supported by this loader; use ``--opportunities-json``
    for an explicit offline opportunity set.
    """

    del data_dir  # retained for callers that pass the same argument shape
    if not postgres:
        raise ResumeIntelligenceError(
            "--current-assessments requires --postgres; "
            "use --opportunities-json for an explicit offline opportunity set"
        )
    run_id = str(run_id or "").strip()
    if not run_id:
        raise ResumeIntelligenceError("run_id is required")
    try:
        evidence = _load_career_evidence(run_id)
        cds = _career_decision_support_module()
        report = cds.build_career_decision_support(evidence)
    except ResumeIntelligenceError:
        raise
    except Exception as exc:
        raise ResumeIntelligenceError(
            f"unable to load current assessments for run {run_id}: {exc}"
        ) from exc
    return _opportunities_from_career_report(report)


def _resume_metadata(candidate: Mapping[str, Any]) -> Mapping[str, Any]:
    section = _candidate_section(candidate)
    resume = section.get("resume")
    return resume if isinstance(resume, Mapping) else {}


def _read_plain_text_resume(path: Path, label: str) -> tuple[str, str]:
    """Read a plain-text resume export and reject empty, missing, or binary files."""

    if not path.is_file():
        raise ResumeIntelligenceError(f"{label} is not a regular file: {path}")
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ResumeIntelligenceError(f"unable to read resume {path}: {exc}") from exc
    if data.startswith(b"PK\x03\x04") or data.startswith(b"%PDF"):
        raise ResumeIntelligenceError(
            f"resume export appears binary; provide plain text, not {path}"
        )
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ResumeIntelligenceError(
            f"unable to read resume {path}: not valid UTF-8 plain text"
        ) from exc
    if "\x00" in text:
        raise ResumeIntelligenceError(
            f"resume export appears binary; provide plain text, not {path}"
        )
    if not text.strip():
        raise ResumeIntelligenceError(f"resume is empty: {path}")
    return text, f"local plain-text resume file: {path}"


def load_resume_for_integration(
    candidate: Mapping[str, Any],
    *,
    resume_path: Path | str | None = None,
    resume_text: str | None = None,
    resume_reference: str | None = None,
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
) -> ExtractionResult:
    """Load actual resume content through the shared extraction capability.

    An explicit local path or text is an override, but it still goes through
    the same extractor/provenance path.  Without an override, the candidate's
    configured resume (local canonical, or legacy Google Drive/Docs) is loaded.
    """

    if resume_text is not None and resume_path is not None:
        raise ResumeIntelligenceError(
            "--resume-text and --resume-path cannot be combined"
        )
    if resume_text is not None:
        if not isinstance(resume_text, str) or not resume_text.strip():
            raise ResumeIntelligenceError("resume_text must be non-empty text")
        try:
            return explicit_text_result(
                resume_text,
                reference=resume_reference or "explicit --resume-text",
            )
        except ResumeAccessError as exc:
            raise ResumeIntelligenceError(str(exc)) from exc
    if resume_path is not None:
        try:
            return load_resume_file(resume_path, cache_dir=cache_dir)
        except ResumeAccessError as exc:
            raise ResumeIntelligenceError(str(exc)) from exc
    try:
        return load_resume_evidence(candidate, cache_dir=cache_dir)
    except ResumeAccessError as exc:
        raise ResumeIntelligenceError(str(exc)) from exc


def _provenance_summary(evidence: ExtractionResult) -> str:
    identity = evidence.identity
    version = identity.version or "unknown version"
    return (
        f"{identity.provider}:{identity.file_id} "
        f"({evidence.input_format}, {evidence.status}, "
        f"version={version}, sha256={identity.sha256 or 'unavailable'})"
    )


def _resolve_targets(
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    target_roles: Sequence[str] | None,
    adjacent_specialisations: Sequence[str] | None,
) -> tuple[list[str] | None, list[str] | None]:
    candidate_section = _candidate_section(candidate)
    interests = candidate_section.get("career_interests")
    if not isinstance(interests, Mapping):
        interests = {}

    candidate_roles = _string_list(interests.get("roles") or [], "career_interests.roles")
    candidate_adjacent = _string_list(
        interests.get("adjacent_specialisations") or [],
        "career_interests.adjacent_specialisations",
    )

    preference_roles: list[str] = []
    job_search = preferences.get("job_search")
    if isinstance(job_search, Mapping):
        preference_roles = _string_list(job_search.get("target_roles") or [], "job_search.target_roles")

    roles = (
        _string_list(target_roles, "target_roles")
        if target_roles is not None
        else (candidate_roles or preference_roles)
    )
    adjacent = (
        _string_list(adjacent_specialisations, "adjacent_specialisations")
        if adjacent_specialisations is not None
        else candidate_adjacent
    )
    return (roles or None), (adjacent or None)


def _candidate_for_core(
    candidate: Mapping[str, Any],
    resume_reference: str,
) -> dict[str, Any]:
    """Use the actual text source in evidence provenance.

    The candidate profile remains the source of all profile/employment/project
    evidence.  Only the resume reference is aligned with the text actually
    supplied for this read-only analysis.
    """

    result = copy.deepcopy(dict(candidate))
    candidate_section = result.get("candidate")
    if isinstance(candidate_section, Mapping):
        section: dict[str, Any] = dict(candidate_section)
    else:
        section = dict(result)
    result["candidate"] = section
    resume_value = section.get("resume")
    if isinstance(resume_value, dict):
        resume = resume_value
    else:
        resume = {}
        section["resume"] = resume
    resume["file_id"] = resume_reference
    return result


def _coerce_research_brief(
    value: ResearchBrief | Mapping[str, Any] | None,
    *,
    allowed_domains: Sequence[str] | None = None,
) -> ResearchBrief | None:
    if value is None:
        return None
    if isinstance(value, ResearchBrief):
        return enforce_research_brief_domains(value, allowed_domains)
    return validate_research_brief(value, allowed_domains=allowed_domains)


def _research_allowed_domains(
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
) -> tuple[str, ...] | None:
    """Collect explicitly selected career domains from candidate/preferences.

    Returns ``None`` when neither source declares domains, so the brief's own
    declared target domains remain internally consistent rather than being
    rejected by an absent allow-list.
    """
    collected: list[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str):
            cleaned = " ".join(value.split())
            if cleaned and cleaned not in collected:
                collected.append(cleaned)
        elif isinstance(value, (list, tuple)):
            for item in value:
                add(item)

    def domains_from(source: Mapping[str, Any]) -> None:
        nested = source.get("candidate")
        data: Mapping[str, Any] = nested if isinstance(nested, Mapping) else source
        interests = data.get("career_interests")
        if isinstance(interests, Mapping):
            add(interests.get("domains"))
        add(data.get("target_domains"))
        job_search = data.get("job_search")
        if isinstance(job_search, Mapping):
            add(job_search.get("target_domains"))

    domains_from(candidate)
    domains_from(preferences)
    return tuple(collected) or None


def run_resume_intelligence(
    *,
    candidate: Mapping[str, Any],
    preferences: Mapping[str, Any],
    resume_text: str,
    opportunities: Sequence[Mapping[str, Any]],
    target_roles: Sequence[str] | None = None,
    adjacent_specialisations: Sequence[str] | None = None,
    model: Any | None = None,
    resume_reference: str = "resume.txt",
    input_format: str = "PLAIN_TEXT",
    document_structure: Mapping[str, Any] | None = None,
    research_brief: ResearchBrief | Mapping[str, Any] | None = None,
    level: str = core.LEVEL,
    allowed_domains: Sequence[str] | None = None,
) -> core.AnalysisResult:
    """Run the isolated core on explicit, already-collected inputs.

    ``model`` must be a Hermes-supplied completion source (or an injected
    offline test double). There is no default proxy or model; JobQuest never
    selects a provider or executes an LLM.
    ``input_format`` and ``document_structure`` describe the extracted resume
    so the ATS assessment can distinguish document inspection from parser
    validation. ``research_brief`` is validated and converted to verified,
    market-relevant market-requirement records only when ``level`` is Level 2.
    """
    if not isinstance(candidate, Mapping):
        raise ResumeIntelligenceError("candidate must be a mapping")
    if not isinstance(preferences, Mapping):
        raise ResumeIntelligenceError("preferences must be a mapping")
    if not isinstance(resume_text, str):
        raise ResumeIntelligenceError("resume_text must be a string")
    if not resume_text.strip():
        raise ResumeIntelligenceError("resume_text must be non-empty text")
    if input_format not in {"PLAIN_TEXT", "DOCX", "PDF"}:
        raise ResumeIntelligenceError(
            f"unsupported resume input format: {input_format!r}"
        )
    if level not in {core.LEVEL, core.LEVEL_2}:
        raise ResumeIntelligenceError(f"unsupported analysis level: {level!r}")
    brief = _coerce_research_brief(
        research_brief,
        allowed_domains=allowed_domains,
    )
    if level == core.LEVEL_2:
        if brief is None:
            raise ResumeIntelligenceError(
                "Level 2 analysis requires a validated focused research brief"
            )
        research_records = research_to_market_requirements(brief)
    else:
        if brief is not None:
            raise ResumeIntelligenceError(
                "a research brief is only valid with Level 2 analysis"
            )
        research_records = ()
    normalised_opportunities = _normalise_opportunities(
        [*opportunities, *research_records],
        "evaluated opportunities and verified market research",
    )
    roles, adjacent = _resolve_targets(
        candidate,
        preferences,
        target_roles,
        adjacent_specialisations,
    )
    candidate_for_core = _candidate_for_core(candidate, resume_reference)
    return core.run_analysis(
        candidate=candidate_for_core,
        resume_text=resume_text,
        opportunities=normalised_opportunities,
        target_roles=roles,
        adjacent_specialisations=adjacent,
        model=model,
        input_format=input_format,
        document_structure=document_structure,
        level=level,
    )


def _shorten(value: str, limit: int = 280) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _evidence_counts(
    result: core.AnalysisResult,
) -> Counter[tuple[str, str, str]]:
    return Counter(
        (record.source_type, record.classification, record.experience_context)
        for record in result.evidence
    )


def _report_opportunity_label(item: Mapping[str, Any]) -> str:
    opportunity = item.get("opportunity")
    if not isinstance(opportunity, Mapping):
        opportunity = item
    title = str(
        opportunity.get("job_title")
        or opportunity.get("title")
        or item.get("opportunity_id")
        or "Unknown"
    ).strip()
    company = str(opportunity.get("company") or "").strip()
    return f"{title} @ {company}" if company else title


def _validate_career_context(
    report: Mapping[str, Any],
    opportunities: Sequence[Mapping[str, Any]],
    run_id: str | None,
) -> None:
    """Ensure a supplied Career Decision Support report covers the same run.

    A report from another run would otherwise contaminate the Resume
    Intelligence context.  The check is deliberately identity-based: the
    assessments themselves are not recalculated.
    """

    cds_ids = {
        str(item.get("opportunity_id") or "")
        for item in report.get("opportunities") or ()
        if isinstance(item, Mapping)
    }
    opportunity_ids = {
        str(opportunity.get("opportunity_id") or "")
        for opportunity in opportunities
    }
    if not cds_ids or not opportunity_ids or cds_ids != opportunity_ids:
        raise ResumeIntelligenceError(
            "Career Decision Support report opportunity IDs do not match the "
            f"opportunities for run {run_id or 'explicit opportunities'}; "
            f"report={sorted(cds_ids)} opportunities={sorted(opportunity_ids)}"
        )


def _assessment_context_lines(
    opportunities: Sequence[Mapping[str, Any]],
) -> list[str]:
    """Describe persisted assessment and Employer Intelligence context."""

    lines = [
        "## Persisted assessment and employer context",
        "",
        "These records are reused from the existing run. Resume Intelligence "
        "does not change any assessment outcome, screening decision, or "
        "Employer Intelligence result.",
        "",
    ]
    for opportunity in opportunities:
        assessment = opportunity.get("assessment")
        if not isinstance(assessment, Mapping):
            continue
        title = _opportunity_label(opportunity)
        lines.append(f"### {title}")
        outcome = assessment.get("assessment_outcome") or "UNKNOWN"
        assessment_id = assessment.get("assessment_id") or "unknown"
        lines.append(
            f"- Assessment: `{assessment_id}` — {outcome} "
            f"(status: {assessment.get('assessment_status') or 'unknown'})."
        )
        decision = opportunity.get("decision")
        if isinstance(decision, Mapping) and decision.get("final_outcome"):
            lines.append(
                f"- Screening decision: `{decision.get('final_outcome')}`."
            )
        if assessment.get("uncertainty"):
            lines.append(f"- Assessment uncertainty: {assessment['uncertainty']}")
        missing = assessment.get("missing_information") or []
        if missing:
            lines.append("- Missing information:")
            lines.extend(f"  - {item}" for item in missing)
        employer = opportunity.get("employer_intelligence")
        if isinstance(employer, Mapping) and employer.get("available"):
            primary = employer.get("primary")
            primary = primary if isinstance(primary, Mapping) else {}
            lines.append(
                "- Employer Intelligence: "
                f"{primary.get('entity_type') or 'record'}."
            )
            limitations = primary.get("limitations") or []
            if limitations:
                lines.append("- Employer Intelligence limitations:")
                lines.extend(f"  - {item}" for item in limitations)
            flexibility = primary.get("employer_flexibility_evidence")
            alternatives = primary.get("experience_alternatives_evidence")
            if flexibility:
                lines.append(f"- Employer flexibility evidence: {flexibility}.")
            if alternatives:
                lines.append(
                    f"- Alternative-experience evidence: {alternatives}."
                )
        else:
            lines.append(
                "- Employer Intelligence: no Employer Intelligence record."
            )
        lines.append(
            "- Resume Intelligence does not treat this outcome as Suitable, "
            "Not Suitable, or a rejection."
        )
        lines.append("")
    return lines


def _career_context_lines(report: Mapping[str, Any]) -> list[str]:
    """Summarize a persisted Career Decision Support report without rebuilding it."""

    status = report.get("status")
    status = status if isinstance(status, Mapping) else {}
    candidate = report.get("candidate")
    candidate = candidate if isinstance(candidate, Mapping) else {}
    lines = [
        "## Career Decision Support context",
        "",
        f"- Report status: `{status.get('report_status') or 'unknown'}`.",
    ]
    assessment_counts = status.get("assessment_outcome_counts")
    if isinstance(assessment_counts, Mapping):
        lines.append(
            "- Assessment outcomes: "
            f"`{json.dumps(assessment_counts, sort_keys=True)}`."
        )
    decision_counts = status.get("screening_decision_counts")
    if isinstance(decision_counts, Mapping):
        lines.append(
            "- Screening decisions: "
            f"`{json.dumps(decision_counts, sort_keys=True)}`."
        )
    gaps = candidate.get("candidate_evidence_gaps") or []
    if gaps:
        lines.append(
            "- Candidate evidence gaps: "
            + "; ".join(str(item) for item in gaps)
            + "."
        )
    for item in report.get("opportunities") or ():
        if not isinstance(item, Mapping):
            continue
        lines.append("")
        lines.append(f"### {_report_opportunity_label(item)}")
        assessment = item.get("assessment")
        assessment = assessment if isinstance(assessment, Mapping) else {}
        if assessment.get("assessment_outcome"):
            lines.append(
                f"- Assessment: {assessment['assessment_outcome']}."
            )
        missing = item.get("missing_information") or []
        if missing:
            lines.append(
                "- Missing information: "
                + " ".join(str(value) for value in missing)
                + "."
            )
        conditions = item.get("decision_conditions") or []
        if conditions:
            lines.append(
                "- Decision conditions: "
                + " ".join(str(value) for value in conditions)
                + "."
            )
    lines.extend(
        [
            "",
            "This section reuses the persisted Career Decision Support report; "
            "it does not rebuild, replace, or change it.",
        ]
    )
    return lines


def _opportunity_label(opportunity: Mapping[str, Any]) -> str:
    title = str(opportunity.get("job_title") or opportunity.get("title") or "Unknown").strip()
    company = str(opportunity.get("company") or "").strip()
    return f"{title} @ {company}" if company else title


def _opportunity_source_type(opportunity: Mapping[str, Any]) -> str:
    kind = str(
        opportunity.get("source_type") or opportunity.get("kind") or "job_description"
    ).strip().lower()
    return "MARKET_REQUIREMENT" if kind in {"market", "market_requirement", "market_requirements"} else "JOB_DESCRIPTION"


def _opportunity_requirement_count(
    opportunity: Mapping[str, Any],
    evidence: Sequence[core.EvidenceRecord],
) -> int:
    label = _opportunity_label(opportunity)
    return sum(
        1
        for record in evidence
        if record.source_type in core.MARKET_EVIDENCE_SOURCES
        and record.source_reference == label
    )


def _confirmation_questions(result: core.AnalysisResult) -> list[str]:
    questions: list[str] = []

    def add(question: str) -> None:
        cleaned = " ".join(str(question).split())
        if cleaned and cleaned not in questions:
            questions.append(cleaned)

    for recommendation in result.recommendations:
        if recommendation.candidate_confirmation_required:
            add(recommendation.candidate_confirmation_question)
    if result.ats_assessment is not None:
        for finding in result.ats_assessment.findings:
            if finding.candidate_confirmation_required:
                add(finding.candidate_confirmation_question)
    return questions


def _recommendation_lines(recommendation: core.RecommendationRecord) -> list[str]:
    lines = [
        f"### {recommendation.recommendation_id} — "
        f"{recommendation.category} ({recommendation.priority})",
        "",
        f"- Section: {recommendation.relevant_section}",
        f"- Issue: {core.ISSUE_LABELS.get(recommendation.issue_or_opportunity, recommendation.issue_or_opportunity)}",
        f"- Rationale: {core.RATIONALE_LABELS.get(recommendation.rationale, recommendation.rationale)}",
        f"- Confidence: {recommendation.confidence}; "
        f"Established/inference: {recommendation.established_vs_inference}",
    ]
    if recommendation.uncertainty.strip():
        lines.append(f"- Uncertainty: {recommendation.uncertainty}")
    if recommendation.target_roles_or_specialisations:
        lines.append(
            "- Target roles/specialisations: "
            + ", ".join(recommendation.target_roles_or_specialisations)
        )
    if recommendation.ats_market_relevance.strip():
        lines.append(f"- ATS/market relevance: {recommendation.ats_market_relevance}")
    if recommendation.requirement_evidence_ids:
        lines.append(
            "- Requirement evidence: " + ", ".join(recommendation.requirement_evidence_ids)
        )
    if recommendation.gap_capability.strip():
        lines.append(f"- Gap capability: {recommendation.gap_capability}")
    if recommendation.suggested_wording.strip():
        lines.append(f"- Suggested wording: {recommendation.suggested_wording}")
    lines.append("- Claims:")
    for claim in recommendation.claims:
        lines.append(f"  - {claim.claim_id} ({claim.evidence_ids[0]}): {claim.text}")
    if recommendation.candidate_confirmation_required:
        lines.append(
            "- Candidate confirmation: "
            + (recommendation.candidate_confirmation_question or "required")
        )
    else:
        lines.append("- Candidate confirmation: not required")
    lines.append("")
    return lines


def _ats_finding_lines(finding: core.AtsFinding) -> list[str]:
    lines = [
        f"### {finding.finding_id} — {finding.dimension} / {finding.finding_type}",
        "",
        f"- Candidate support: {finding.candidate_support}",
        f"- Confidence: {finding.confidence}; "
        f"Established/inference: {finding.established_vs_inference}",
    ]
    if finding.term_or_phrase.strip():
        lines.append(f"- Term/phrase: {finding.term_or_phrase}")
    if finding.section.strip():
        lines.append(f"- Section: {finding.section}")
    if finding.requirement_evidence_ids:
        lines.append(
            "- Requirement evidence: " + ", ".join(finding.requirement_evidence_ids)
        )
    if finding.resume_evidence_ids:
        lines.append("- Candidate evidence: " + ", ".join(finding.resume_evidence_ids))
    if finding.uncertainty.strip():
        lines.append(f"- Uncertainty: {finding.uncertainty}")
    if finding.claims:
        lines.append("- Claims:")
        for claim in finding.claims:
            lines.append(f"  - {claim.claim_id} ({claim.evidence_ids[0]}): {claim.text}")
    if finding.candidate_confirmation_required:
        lines.append(
            "- Candidate confirmation: "
            + (finding.candidate_confirmation_question or "required")
        )
    else:
        lines.append("- Candidate confirmation: not required")
    if finding.related_recommendation_ids:
        lines.append(
            "- Related recommendations: "
            + ", ".join(finding.related_recommendation_ids)
        )
    lines.append("")
    return lines


def _research_source_summary(source: Mapping[str, Any]) -> str:
    parts = [
        f"{source.get('source_id')}: {source.get('title')}",
    ]
    if source.get("publisher"):
        parts.append(str(source["publisher"]))
    if source.get("reference"):
        parts.append(str(source["reference"]))
    dates = []
    if source.get("published_at"):
        dates.append(f"published {source['published_at']}")
    if source.get("accessed_at"):
        dates.append(f"accessed {source['accessed_at']}")
    if dates:
        parts.append("; ".join(dates))
    if source.get("attribution"):
        parts.append(f"attribution: {source['attribution']}")
    if source.get("limitations"):
        parts.append(f"source limitations: {source['limitations']}")
    return "; ".join(parts)


def _research_finding_lines(
    finding: Mapping[str, Any],
    sources: Mapping[str, Mapping[str, Any]],
    used_finding_ids: set[str],
) -> list[str]:
    finding_id = str(finding.get("finding_id") or "")
    status = str(finding.get("status") or "")
    label = {
        "verified": "VERIFIED",
        "model_inference": "MODEL INFERENCE",
        "unanswered": "UNANSWERED",
    }.get(status, status.upper())
    relevance = ", ".join(str(item) for item in (finding.get("relevance") or ()))
    lines = [
        f"- **{finding_id} — {label}** {finding.get('claim')}",
        "",
        f"  - Relevance: {relevance or 'not specified'}",
        f"  - Source attribution: {finding.get('source_attribution')}",
    ]
    source_ids = [str(item) for item in (finding.get("source_ids") or ())]
    if source_ids:
        lines.append(
            "  - Sources: "
            + "; ".join(_research_source_summary(sources[source_id]) for source_id in source_ids)
        )
    else:
        lines.append("  - Sources: none")
    if finding.get("published_at") or finding.get("accessed_at"):
        dates = []
        if finding.get("published_at"):
            dates.append(f"published {finding['published_at']}")
        if finding.get("accessed_at"):
            dates.append(f"accessed {finding['accessed_at']}")
        lines.append("  - Finding dates: " + "; ".join(dates))
    lines.append(f"  - Limitations: {finding.get('limitations')}")
    lines.append(f"  - Uncertainty: {finding.get('uncertainty')}")
    if finding.get("candidate_confirmation_required"):
        lines.append(
            "  - Candidate confirmation: "
            + str(finding.get("candidate_confirmation_question") or "required")
        )
    else:
        lines.append("  - Candidate confirmation: not required")
    lines.append(
        "  - Used as a verified market requirement: "
        + ("yes" if finding_id in used_finding_ids else "no")
    )
    if finding.get("notes"):
        lines.append(f"  - Notes: {finding['notes']}")
    lines.append("")
    return lines


def _research_section_lines(
    research_brief: Mapping[str, Any],
    market_requirements: Sequence[Mapping[str, Any]],
    research_source: str | None,
) -> list[str]:
    data = dict(research_brief)
    raw_scope = data.get("scope")
    scope: Mapping[str, Any] = raw_scope if isinstance(raw_scope, Mapping) else {}
    findings = [item for item in (data.get("findings") or []) if isinstance(item, Mapping)]
    counts = {status: 0 for status in ("verified", "model_inference", "unanswered")}
    for finding in findings:
        status = str(finding.get("status") or "")
        if status in counts:
            counts[status] += 1
    used_finding_ids: set[str] = set()
    for item in market_requirements:
        research = item.get("research")
        if isinstance(research, Mapping):
            used_finding_ids.add(str(research.get("finding_id") or ""))
    sources = {
        str(source.get("source_id")): source
        for source in (data.get("sources") or ())
        if isinstance(source, Mapping) and source.get("source_id")
    }
    lines = [
        "## Market research",
        "",
        f"- Prepared: {data.get('prepared_at') or 'unknown'}",
        f"- Career direction: {scope.get('career_direction') or 'not specified'}",
        f"- Target roles: "
        + ", ".join(str(item) for item in (scope.get("target_roles") or ()))
        or "not specified",
        (
            "- Target domains: "
            + ", ".join(str(item) for item in (scope.get("target_domains") or ()))
            if scope.get("target_domains")
            else "- Target domains: not specified"
        ),
        (
            "- Adjacent roles: "
            + "; ".join(
                f"{entry.get('role')} ({entry.get('domain')})"
                if isinstance(entry, Mapping)
                else str(entry)
                for entry in (scope.get("adjacent_roles") or ())
            )
            if scope.get("adjacent_roles")
            else "- Adjacent roles: none specified"
        ),
        (
            "- Research questions: "
            + "; ".join(str(item) for item in (scope.get("research_questions") or ()))
            if scope.get("research_questions")
            else "- Research questions: not itemized"
        ),
        f"- Methodology: {data.get('methodology') or 'not specified'}",
        f"- Brief limitations: {data.get('brief_limitations') or 'none specified'}",
        f"- Source: {research_source or 'embedded in the analysis request'}",
        (
            f"- Finding counts: {counts['verified']} verified, "
            f"{counts['model_inference']} model inference, "
            f"{counts['unanswered']} unanswered"
        ),
        f"- Verified market requirements used in analysis: {len(market_requirements)}",
        "",
    ]
    if market_requirements:
        lines.append("### Verified market requirements used")
        lines.append("")
        for requirement in market_requirements:
            lines.append(f"- {requirement.get('job_title')}: {requirement.get('description')}")
            research = requirement.get("research")
            if isinstance(research, Mapping):
                lines.append(
                    "  - Source reference: "
                    + str(research.get("source_reference") or "unspecified")
                )
        lines.append("")
    lines.append("### Research findings and provenance")
    lines.append("")
    for finding in findings:
        finding_id = str(finding.get("finding_id") or "")
        lines.extend(_research_finding_lines(finding, sources, used_finding_ids))
    lines.extend(
        [
            "Verified findings were used only when they were market-relevant; model "
            "inferences and unanswered questions are retained for transparency and "
            "are not presented as verified market requirements. Research does not "
            "replace the actual resume or the structured candidate profile, and ATS "
            "remains a cross-cutting assessment rather than a recommendation category.",
            "",
        ]
    )
    return lines


def build_report(
    result: core.AnalysisResult,
    *,
    opportunities: Sequence[Mapping[str, Any]],
    resume_source: str,
    resume_evidence: ExtractionResult,
    opportunity_source: str,
    run_id: str | None = None,
    research_brief: Mapping[str, Any] | None = None,
    research_source: str | None = None,
    career_decision_support: Mapping[str, Any] | None = None,
    career_decision_support_source: str | None = None,
    level: str = core.LEVEL,
) -> str:
    if level not in {core.LEVEL, core.LEVEL_2}:
        raise ResumeIntelligenceError(f"unsupported analysis level: {level!r}")
    if level == core.LEVEL_2 and research_brief is None:
        raise ResumeIntelligenceError(
            "Level 2 report requires a validated research brief"
        )
    if level == core.LEVEL and research_brief is not None:
        raise ResumeIntelligenceError(
            "a research brief is only valid with Level 2 reporting"
        )
    market_requirements = (
        research_to_market_requirements(research_brief)
        if research_brief is not None
        else ()
    )
    identity = resume_evidence.identity
    structure = resume_evidence.structure
    lines = [
        "# Resume Intelligence",
        "",
        f"Candidate: {result.candidate_id}",
        f"Resume: {result.resume_reference}",
        f"Resume source: {resume_source}",
        f"Resume document reviewed: yes",
        f"Resume extraction status: {resume_evidence.status}",
        f"Resume input format: {resume_evidence.input_format}",
        f"Resume document name: {identity.name or identity.file_id}",
        f"Resume provider/file ID: {identity.provider}:{identity.file_id}",
        f"Resume version/modified: {identity.version or 'unknown'} / "
        f"{identity.modified_time or 'unknown'}",
        f"Resume SHA-256: {identity.sha256 or 'unavailable'}",
        f"Resume structure: pages={structure.page_count}, "
        f"paragraphs={structure.paragraph_count}, headings={structure.heading_count}, "
        f"tables={structure.table_count}, sections={structure.section_count}, "
        f"images={structure.image_count}",
        f"Resume extraction: extractor={resume_evidence.extractor}, "
        f"extracted_at={resume_evidence.extracted_at}, "
        f"cache_key={resume_evidence.cache_key or 'none'}",
        f"Opportunity source: {opportunity_source}"
        + (f" (run: {run_id})" if run_id else ""),
        (
            f"Career Decision Support context: {career_decision_support_source}"
            if career_decision_support_source
            else "Career Decision Support context: not used"
        ),
        (
            f"Deeper research: included"
            + (f" (brief source: {research_source})" if research_source else " (embedded)")
        )
        if research_brief is not None
        else "Deeper research: not run",
        "",
        "Mode: read-only, isolated analysis. This component did not modify the "
        "candidate profile, resume, opportunity records, or any reporting artifact.",
        "",
        "## Resume document",
        "",
        f"- Source: {resume_source}",
        f"- Document identity: provider={identity.provider}, "
        f"file_id={identity.file_id}, name={identity.name or '(unnamed)'}, "
        f"mime_type={identity.mime_type or 'unknown'}, "
        f"size_bytes={identity.size_bytes if identity.size_bytes is not None else 'unknown'}, "
        f"version={identity.version or 'unknown'}, "
        f"modified_time={identity.modified_time or 'unknown'}",
        f"- Extraction: status={resume_evidence.status}, "
        f"format={resume_evidence.input_format}, extractor={resume_evidence.extractor}, "
        f"extracted_at={resume_evidence.extracted_at}, "
        f"cache_key={resume_evidence.cache_key or 'none'}",
        f"- Structure metadata: page_count={structure.page_count}, "
        f"paragraph_count={structure.paragraph_count}, "
        f"heading_count={structure.heading_count}, "
        f"table_count={structure.table_count}, "
        f"section_count={structure.section_count}, "
        f"image_count={structure.image_count}, "
        f"page_size={structure.page_size or 'unknown'}",
        f"- Header/footer text available: "
        f"{'yes' if structure.header_footer_text else 'no'}"
        + (
            f" ({structure.header_footer_text[:200]!r})"
            if structure.header_footer_text
            else ""
        ),
        f"- Extraction warnings: {', '.join(resume_evidence.warnings) or 'none'}",
        f"- Extraction errors: {', '.join(resume_evidence.errors) or 'none'}",
        "- Document structure inspection is not an ATS parser validation; "
        "see the ATS findings and limitations for that distinction.",
        "",
        "## Candidate evidence considered",
        "",
        f"Evidence records: {len(result.evidence)}",
        "",
        "| Source | Classification | Experience context | Count |",
        "|---|---|---|---:|",
    ]
    counts = _evidence_counts(result)
    for (source_type, classification, context), count in sorted(counts.items()):
        lines.append(f"| {source_type} | {classification} | {context} | {count} |")
    lines.extend(
        [
            "",
            "| Evidence ID | Source | Context | Claim |",
            "|---|---|---|---|",
        ]
    )
    for record in result.evidence:
        lines.append(
            f"| {record.evidence_id} | {record.source_type} | "
            f"{record.experience_context} | {_shorten(record.claim_or_capability, 240)} |"
        )
    lines.extend(
        [
            "",
            "## Opportunities and requirements considered",
            "",
        ]
    )
    if not opportunities:
        lines.append("No evaluated opportunities were supplied; ATS scope is limited "
                     "to general readability.")
    else:
        for opportunity in opportunities:
            lines.append(
                f"- {_opportunity_label(opportunity)} — "
                f"{_opportunity_source_type(opportunity)}; "
                f"{_opportunity_requirement_count(opportunity, result.evidence)} "
                "requirement evidence record(s)."
            )
    lines.extend(
        [
            "",
        ]
    )
    if any(isinstance(opportunity.get("assessment"), Mapping) for opportunity in opportunities):
        lines.extend(_assessment_context_lines(opportunities))
    if career_decision_support is not None:
        lines.extend(_career_context_lines(career_decision_support))
    if research_brief is not None:
        lines.extend(
            _research_section_lines(
                research_brief,
                market_requirements,
                research_source,
            )
        )
    else:
        lines.extend(
            [
                "## Market research",
                "",
                "Deeper market/employer research was not run. This analysis is "
                "limited to the supplied evaluated opportunities and "
                "candidate/resume evidence.",
                "",
            ]
        )
    lines.extend(
        [
            "## Recommendations",
            "",
        ]
    )
    if result.recommendations:
        for recommendation in result.recommendations:
            lines.extend(_recommendation_lines(recommendation))
    else:
        lines.append("No recommendations were justified by the supplied evidence.")
        lines.append("")

    lines.extend(["## ATS assessment (cross-cutting)", ""])
    if result.ats_assessment is None:
        lines.append("ATS assessment was not produced.")
    else:
        assessment = result.ats_assessment
        lines.extend(
            [
                f"- Basis: {assessment.basis}",
                f"- Target roles/specialisations: "
                f"{', '.join(assessment.target_roles_or_specialisations)}",
                f"- Input format: {assessment.input_format}; parser tested: "
                f"{str(assessment.parser_tested).lower()}",
                f"- Requirement evidence IDs: "
                f"{', '.join(assessment.requirement_evidence_ids) or '(none)'}",
                "",
                "| Dimension | Finding | Type | Candidate support | Confidence | Established/inference | Confirmation |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for finding in assessment.findings:
            lines.append(
                f"| {finding.dimension} | {finding.finding_id} | {finding.finding_type} | "
                f"{finding.candidate_support} | {finding.confidence} | "
                f"{finding.established_vs_inference} | "
                f"{'yes' if finding.candidate_confirmation_required else 'no'} |"
            )
        lines.append("")
        for finding in assessment.findings:
            lines.extend(_ats_finding_lines(finding))
        lines.extend(
            [
                "### ATS limitations",
                "",
            ]
        )
        if result.ats_assessment.input_format == "PLAIN_TEXT":
            lines.extend(
                [
                    "- Input is plain text; visual layout, columns, tables, "
                    "headers/footers, typography, and actual ATS parsing are "
                    "not assessable.",
                ]
            )
        else:
            lines.extend(
                [
                    f"- Input is {result.ats_assessment.input_format}; document "
                    "structure/metadata inspection is not an ATS parser "
                    "validation, and no parser was tested.",
                ]
            )
        lines.extend(
            [
                "- No parser was tested and no ATS score, ranking, or hiring "
                "outcome is claimed.",
                "- Keyword findings are grounded only in the supplied job/market "
                "requirements and candidate evidence; unsupported terms are not "
                "presented as established qualifications.",
                "",
            ]
        )

    lines.extend(["## Candidate confirmation questions", ""])
    questions = _confirmation_questions(result)
    if research_brief is not None:
        for finding in research_brief.get("findings") or ():
            if not isinstance(finding, Mapping):
                continue
            if finding.get("candidate_confirmation_required"):
                question = str(finding.get("candidate_confirmation_question") or "").strip()
                if question and question not in questions:
                    questions.append(question)
    if questions:
        for question in questions:
            lines.append(f"- {question}")
    else:
        lines.append("No candidate confirmation is required by the supplied evidence.")
    lines.append("")

    lines.extend(["## Established facts, inferences and unknowns", ""])
    established = [
        recommendation.recommendation_id
        for recommendation in result.recommendations
        if recommendation.established_vs_inference == "ESTABLISHED"
    ]
    inferred = [
        recommendation.recommendation_id
        for recommendation in result.recommendations
        if recommendation.established_vs_inference in {"INFERRED", "MIXED"}
    ]
    lines.append(f"- Established recommendation IDs: {', '.join(established) or '(none)'}")
    lines.append(
        f"- Inferred/mixed recommendation IDs: {', '.join(inferred) or '(none)'}"
    )
    if result.ats_assessment is not None:
        ats_established = [
            finding.finding_id
            for finding in result.ats_assessment.findings
            if finding.established_vs_inference == "ESTABLISHED"
        ]
        ats_inferred = [
            finding.finding_id
            for finding in result.ats_assessment.findings
            if finding.established_vs_inference in {"INFERRED", "MIXED"}
        ]
        lines.append(
            f"- Established ATS finding IDs: {', '.join(ats_established) or '(none)'}"
        )
        lines.append(
            f"- Inferred/mixed ATS finding IDs: {', '.join(ats_inferred) or '(none)'}"
        )
    unknowns = [
        record.evidence_id
        for record in result.evidence
        if record.classification in {"UNKNOWN", "AWAITING_CONFIRMATION", "INFERRED"}
        or record.uncertainty.strip()
    ]
    lines.append(
        f"- Evidence requiring caution/unknown status: "
        f"{', '.join(unknowns) or '(none)'}"
    )
    lines.append(
        "- Missing evidence is not treated as proof that a capability is absent; "
        "confirmation questions identify what the candidate should verify."
    )
    lines.append("")
    lines.extend(
        [
            "## Limitations",
            "",
        ]
    )
    if level == core.LEVEL:
        lines.append(
            "- This is a Resume Intelligence analysis using existing JobQuest "
            "evidence only. It did not run discovery, deeper market/employer "
            "research, employer research, or the full pipeline."
        )
    else:
        lines.append(
            "- This is a Resume Intelligence analysis with deeper "
            "market/employer research included from a validated brief produced "
            "by the existing Hermes research workflow. This component did not "
            "perform web search or fetch sources. Only verified, market-relevant "
            "findings were converted into market-requirement evidence; model "
            "inferences and unanswered questions were retained for transparency "
            "and were not treated as verified requirements."
        )
    lines.extend(
        [
            f"- Input format is {resume_evidence.input_format}. Document "
            "structure/metadata inspection is not an ATS parser validation, "
            "and no ATS parser was tested.",
        ]
    )
    outcomes = [
        (opportunity.get("assessment") or {}).get("assessment_outcome")
        for opportunity in opportunities
        if isinstance(opportunity.get("assessment"), Mapping)
    ]
    if outcomes and all(
        outcome == "INSUFFICIENT_INFORMATION" for outcome in outcomes
    ):
        lines.append(
            f"- All {len(outcomes)} scoped assessments are "
            "INSUFFICIENT_INFORMATION and the corresponding screening "
            "decisions are DEFER; this report is information-gated and makes "
            "no suitability or application recommendation."
        )
    if career_decision_support is not None:
        status = career_decision_support.get("status")
        if isinstance(status, Mapping) and status.get("all_insufficient_information"):
            lines.append(
                "- The reused Career Decision Support report confirms that all "
                "scoped outcomes are information-deficit/non-rejection records; "
                "it is not a suitability or application recommendation."
            )
    lines.extend(
        [
            "- Recommendations are advisory and read-only. They do not modify "
            "the resume or make an application decision.",
            "",
        ]
    )
    return "\n".join(lines)


def analyze_resume_intelligence(
    *,
    candidate_path: Path | str,
    preferences_path: Path | str,
    opportunities: Sequence[Mapping[str, Any]],
    opportunity_source: str,
    run_id: str | None = None,
    target_roles: Sequence[str] | None = None,
    adjacent_specialisations: Sequence[str] | None = None,
    model: Any | None = None,
    resume_path: Path | str | None = None,
    resume_text: str | None = None,
    resume_reference: str | None = None,
    resume_evidence: ExtractionResult | None = None,
    research_brief: ResearchBrief | Mapping[str, Any] | None = None,
    research_source: str | None = None,
    career_decision_support: Mapping[str, Any] | None = None,
    career_decision_support_source: str | None = None,
    level: str = core.LEVEL,
) -> dict[str, Any]:
    if model is None:
        raise ResumeIntelligenceError(
            "a Hermes-supplied completion source is required; "
            "Resume Intelligence must not default to an internal proxy or model"
        )
    candidate = _load_yaml_mapping(Path(candidate_path), "candidate profile")
    preferences = _load_yaml_mapping(Path(preferences_path), "preferences")
    allowed_domains = _research_allowed_domains(candidate, preferences)
    try:
        brief = _coerce_research_brief(
            research_brief,
            allowed_domains=allowed_domains,
        )
    except ResearchError as exc:
        raise ResumeIntelligenceError(str(exc)) from exc
    if level == core.LEVEL_2:
        if brief is None:
            raise ResumeIntelligenceError(
                "Level 2 analysis requires a validated focused research brief"
            )
    elif brief is not None:
        raise ResumeIntelligenceError(
            "a research brief is only valid with Level 2 analysis"
        )
    if resume_evidence is None:
        try:
            resume_evidence = load_resume_for_integration(
                candidate,
                resume_path=resume_path,
                resume_text=resume_text,
                resume_reference=resume_reference,
            )
        except ResumeIntelligenceError as exc:
            raise ResumeIntelligenceError(str(exc)) from exc
    if resume_evidence.status != "EXTRACTED":
        raise ResumeIntelligenceError(
            "resume extraction did not produce extractable text: "
            f"{resume_evidence.status} "
            f"({', '.join(resume_evidence.errors) or 'no error detail'})"
        )
    provenance = _provenance_summary(resume_evidence)
    result = run_resume_intelligence(
        candidate=candidate,
        preferences=preferences,
        resume_text=resume_evidence.text,
        opportunities=opportunities,
        target_roles=target_roles,
        adjacent_specialisations=adjacent_specialisations,
        model=model,
        resume_reference=provenance,
        input_format=resume_evidence.input_format,
        document_structure=resume_evidence.structure.to_dict(),
        research_brief=brief,
        level=level,
        allowed_domains=allowed_domains,
    )
    report = build_report(
        result,
        opportunities=opportunities,
        resume_source=provenance,
        resume_evidence=resume_evidence,
        opportunity_source=opportunity_source,
        run_id=run_id,
        research_brief=research_brief_to_dict(brief) if brief is not None else None,
        research_source=research_source,
        career_decision_support=career_decision_support,
        career_decision_support_source=career_decision_support_source,
        level=level,
    )
    payload = result.to_dict()
    payload.update(
        {
            "level": level,
            "mode": "READ_ONLY_ISOLATED",
            "resume_evidence": resume_evidence.to_dict(),
            "resume_source": provenance,
            "research": (
                research_brief_to_dict(brief) if brief is not None else None
            ),
            "research_source": research_source,
            "research_status": (
                research_status_summary(brief) if brief is not None else None
            ),
            "career_decision_support": (
                {
                    "report_status": (
                        career_decision_support.get("status") or {}
                    ).get("report_status"),
                    "report_fingerprint": career_decision_support.get(
                        "report_fingerprint"
                    ),
                    "opportunity_ids": [
                        item.get("opportunity_id")
                        for item in (
                            career_decision_support.get("opportunities") or ()
                        )
                        if isinstance(item, Mapping)
                    ],
                }
                if career_decision_support is not None
                else None
            ),
            "ats": (
                asdict(result.ats_assessment)
                if result.ats_assessment is not None
                else None
            ),
            "sources": {
                "candidate_profile": str(Path(candidate_path)),
                "preferences": str(Path(preferences_path)),
                "resume": provenance,
                "resume_document": resume_evidence.identity.to_dict(),
                "resume_extraction": {
                    "status": resume_evidence.status,
                    "input_format": resume_evidence.input_format,
                    "source_type": resume_evidence.source_type,
                    "extractor": resume_evidence.extractor,
                    "extracted_at": resume_evidence.extracted_at,
                    "cache_key": resume_evidence.cache_key,
                    "warnings": list(resume_evidence.warnings),
                    "errors": list(resume_evidence.errors),
                },
                "opportunities": opportunity_source,
                "run_id": run_id,
                "career_decision_support": career_decision_support_source,
            },
            "confirmation_questions": _confirmation_questions(result),
            "report": report,
        }
    )
    return payload


class _StaticCompletionSource:
    """Injected completion source for explicit Hermes-supplied JSON."""

    def __init__(self, payload: Mapping[str, Any]) -> None:
        self.payload = payload

    def complete(
        self,
        prompt: str,
        *,
        stage: str,
        purpose: str,
    ) -> Mapping[str, Any]:
        return {
            "content": json.dumps(self.payload, sort_keys=True),
            "model": "hermes-supplied",
            "usage": {},
            "cost": 0.0,
            "cost_known": True,
        }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run the isolated, read-only Resume Intelligence analysis at "
            "Level 1 (existing evidence) or Level 2 (plus a validated "
            "focused research brief)."
        )
    )
    parser.add_argument("--candidate", required=True, type=Path, help="candidate profile YAML")
    parser.add_argument(
        "--preferences",
        type=Path,
        default=DEFAULT_PREFERENCES,
        help="preferences YAML (default: config/local/preferences.yaml)",
    )
    parser.add_argument(
        "--resume-path",
        type=Path,
        help=(
            "local plain-text/DOCX/text-PDF resume export override "
            "(must be supported by the shared extractor)"
        ),
    )
    parser.add_argument(
        "--resume-text",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--opportunities-json", type=Path, help="JSON array of evaluated job descriptions")
    parser.add_argument("--run-id", help="existing JobQuest run ID whose current/final evaluations are reused")
    parser.add_argument("--postgres", action="store_true", help="read the run checkpoint/opportunities from PostgreSQL")
    parser.add_argument(
        "--current-assessments",
        action="store_true",
        help=(
            "load current assessment_results and Employer Intelligence context "
            "for --run-id instead of requiring finalized checkpoint evaluations"
        ),
    )
    parser.add_argument(
        "--career-decision-support-json",
        type=Path,
        help=(
            "validated Career Decision Support report JSON whose context is "
            "reused (and not rebuilt) in the Resume Intelligence report"
        ),
    )
    parser.add_argument(
        "--json-data-dir",
        type=Path,
        help="JSON data directory for --run-id (default: $JOBQUEST_DATA_DIR or .jobquest)",
    )
    parser.add_argument(
        "--level",
        type=int,
        choices=(1, 2),
        default=1,
        help=(
            "Resume Intelligence level: 1 uses existing evidence only; "
            "2 requires a validated focused research brief (default: 1)"
        ),
    )
    parser.add_argument(
        "--research-json",
        type=Path,
        help=(
            "validated focused market/employer research brief for --level 2, "
            "produced by the existing Hermes research/verification workflow"
        ),
    )
    parser.add_argument("--target-role", action="append", default=None)
    parser.add_argument("--adjacent-specialisation", action="append", default=None)
    parser.add_argument("--out", type=Path, help="write the Markdown report here")
    parser.add_argument("--json-out", type=Path, help="write the full JSON result here")
    parser.add_argument(
        "--completion-json",
        type=Path,
        help=(
            "explicit Hermes-supplied completion JSON; required for direct "
            "CLI execution because JobQuest must not default to a proxy"
        ),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.current_assessments:
            if args.opportunities_json is not None:
                parser.error("--current-assessments cannot be combined with --opportunities-json")
            if args.run_id is None:
                parser.error("--current-assessments requires --run-id")
            if not args.postgres:
                parser.error("--current-assessments requires --postgres")
        if bool(args.opportunities_json) == bool(args.run_id):
            parser.error("provide exactly one of --opportunities-json or --run-id")
        if args.postgres and not args.run_id:
            parser.error("--postgres requires --run-id")
        if args.json_data_dir is not None and not args.run_id:
            parser.error("--json-data-dir requires --run-id")
        if args.level == 2 and args.research_json is None:
            parser.error("--level 2 requires --research-json")
        if args.level == 1 and args.research_json is not None:
            parser.error("--research-json requires --level 2")
        research_brief = None
        research_source = None
        if args.level == 2:
            assert args.research_json is not None
            try:
                research_brief = load_research_brief(args.research_json)
            except ResearchError as exc:
                raise ResumeIntelligenceError(str(exc)) from exc
            research_source = f"research brief JSON: {args.research_json}"

        if args.completion_json is None:
            raise ResumeIntelligenceError(
                "--completion-json is required for direct CLI execution; "
                "use the Hermes prepare/submit tools for normal operation"
            )
        completion_payload = json.loads(args.completion_json.read_text(encoding="utf-8"))
        if not isinstance(completion_payload, Mapping):
            raise ResumeIntelligenceError("--completion-json must contain a JSON object")
        completion_source = _StaticCompletionSource(dict(completion_payload))

        candidate = _load_yaml_mapping(args.candidate, "candidate profile")
        preferences = _load_yaml_mapping(args.preferences, "preferences")

        career_decision_support = None
        career_decision_support_source = None
        if args.career_decision_support_json is not None:
            try:
                career_decision_support = json.loads(
                    args.career_decision_support_json.read_text(encoding="utf-8")
                )
            except OSError as exc:
                raise ResumeIntelligenceError(
                    f"unable to read Career Decision Support report "
                    f"{args.career_decision_support_json}: {exc}"
                ) from exc
            except json.JSONDecodeError as exc:
                raise ResumeIntelligenceError(
                    f"invalid Career Decision Support report JSON "
                    f"{args.career_decision_support_json}: {exc}"
                ) from exc
            if not isinstance(career_decision_support, Mapping):
                raise ResumeIntelligenceError(
                    "--career-decision-support-json must contain a JSON object"
                )
            career_decision_support_source = (
                "Career Decision Support report JSON: "
                f"{args.career_decision_support_json}"
            )

        if args.current_assessments:
            opportunities = load_run_assessed_opportunities(
                run_id=args.run_id,
                postgres=True,
            )
            opportunity_source = (
                f"current assessment results for run: {args.run_id} (PostgreSQL)"
            )
            run_id = args.run_id
        elif args.opportunities_json is not None:
            opportunities = load_opportunities_json(args.opportunities_json)
            opportunity_source = f"opportunities JSON: {args.opportunities_json}"
            run_id = None
        else:
            assert args.run_id is not None
            opportunities = load_evaluated_opportunities(
                run_id=args.run_id,
                data_dir=args.json_data_dir,
                postgres=args.postgres,
            )
            opportunity_source = (
                f"evaluated run checkpoint: {args.run_id}"
                + (" (PostgreSQL)" if args.postgres else " (JSON data directory)")
            )
            run_id = args.run_id

        if career_decision_support is not None:
            _validate_career_context(
                career_decision_support,
                opportunities,
                args.run_id,
            )

        resume_evidence = load_resume_for_integration(
            candidate,
            resume_path=args.resume_path,
            resume_text=args.resume_text,
        )
        payload = analyze_resume_intelligence(
            candidate_path=args.candidate,
            preferences_path=args.preferences,
            opportunities=opportunities,
            opportunity_source=opportunity_source,
            run_id=run_id,
            target_roles=args.target_role,
            adjacent_specialisations=args.adjacent_specialisation,
            resume_evidence=resume_evidence,
            research_brief=research_brief,
            research_source=research_source,
            career_decision_support=career_decision_support,
            career_decision_support_source=career_decision_support_source,
            level=core.LEVEL if args.level == 1 else core.LEVEL_2,
            model=completion_source,
        )
        report = payload["report"]
        if args.out is not None:
            args.out.write_text(report, encoding="utf-8")
        if args.json_out is not None:
            args.json_out.write_text(
                json.dumps(payload, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        if args.out is None and args.json_out is None:
            print(report)
        return 0
    except (
        ResumeIntelligenceError,
        core.ResumeCoreError,
        core.AnalysisValidationError,
        OSError,
        yaml.YAMLError,
        json.JSONDecodeError,
    ) as exc:
        print(f"resume_intelligence: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())