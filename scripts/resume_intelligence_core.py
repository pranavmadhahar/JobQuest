"""Isolated, read-only Level 1 Resume Intelligence analysis core.

This module deliberately does not import or call the normal JobQuest pipeline,
runner, plugin tools, PostgreSQL repositories, Sheets, Gmail, or external
research adapters. It accepts explicit candidate/profile and plain-text resume
inputs, builds a source-grounded evidence inventory, and asks a
Hermes-supplied completion source for recommendations, returning strictly
validated structured output.

The core never owns a model, proxy, broker or provider adapter. Callers must
inject a Hermes-supplied completion source (or an offline test double); the
core fails closed when no model is supplied. It never calls the normal pipeline
or external research adapters.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

import yaml

class CompletionSource(Protocol):
    def complete(
        self,
        prompt: str,
        *,
        stage: str,
        purpose: str,
    ) -> Mapping[str, Any]:
        ...


SCHEMA_VERSION = "resume-intelligence-core/1"
LEVEL = "Level 1"
LEVEL_2 = "Level 2"

CATEGORIES = {
    "UNDERREPRESENTED_EXPERIENCE",
    "UNVERIFIED_MISSING_EVIDENCE",
    "TRANSFERABLE_STRENGTHS",
    "DEVELOPMENT_GAP",
}

PRIORITIES = {"HIGH", "MEDIUM", "DEVELOPMENT_OPPORTUNITY"}

CLASSIFICATIONS = {
    "DIRECTLY_DOCUMENTED",
    "CANDIDATE_SUPPLEMENTED",
    "PROJECT_DEMONSTRATED",
    "EXTERNALLY_VERIFIED",
    "AWAITING_CONFIRMATION",
    "INFERRED",
    "UNKNOWN",
}

EXPERIENCE_CONTEXTS = {
    "EMPLOYMENT",
    "PROJECT",
    "EDUCATION",
    "TRAINING",
    "TRANSFERABLE",
    "UNKNOWN",
}

SOURCE_TYPES = {
    "RESUME",
    "CANDIDATE_PROFILE",
    "JOB_DESCRIPTION",
    "MARKET_REQUIREMENT",
    "CANDIDATE_CONFIRMATION",
}

CONFIDENCE_VALUES = {"High", "Medium", "Low"}

ESTABLISHED_VS_INFERENCE = {"ESTABLISHED", "INFERRED", "MIXED"}

CANDIDATE_EVIDENCE_SOURCES = {"RESUME", "CANDIDATE_PROFILE", "CANDIDATE_CONFIRMATION"}
MARKET_EVIDENCE_SOURCES = {"JOB_DESCRIPTION", "MARKET_REQUIREMENT"}

RECOMMENDATION_REQUIRED_KEYS = {
    "recommendation_id",
    "category",
    "priority",
    "relevant_section",
    "evidence_ids",
    "issue_or_opportunity",
    "claims",
    "rationale",
    "confidence",
    "established_vs_inference",
    "candidate_confirmation_required",
}

RECOMMENDATION_OPTIONAL_KEYS = {
    "suggested_wording",
    "target_roles_or_specialisations",
    "ats_market_relevance",
    "requirement_evidence_ids",
    "uncertainty",
    "candidate_confirmation_question",
    "gap_capability",
}

RECOMMENDATION_ALLOWED_KEYS = RECOMMENDATION_REQUIRED_KEYS | RECOMMENDATION_OPTIONAL_KEYS

_RESUME_SECTIONS = {
    "professional summary",
    "summary",
    "professional experience",
    "experience",
    "employment",
    "work experience",
    "projects",
    "education",
    "certifications",
    "training",
    "skills",
    "additional information",
    "limitations",
    "other",
}

_SECTION_CONTEXTS = {
    "professional experience": "EMPLOYMENT",
    "experience": "EMPLOYMENT",
    "employment": "EMPLOYMENT",
    "work experience": "EMPLOYMENT",
    "projects": "PROJECT",
    "education": "EDUCATION",
    "certifications": "TRAINING",
    "training": "TRAINING",
    "skills": "UNKNOWN",
    "professional summary": "UNKNOWN",
    "summary": "UNKNOWN",
    "additional information": "UNKNOWN",
    "limitations": "UNKNOWN",
    "other": "UNKNOWN",
}

_NUMERIC_RE = re.compile(r"\d+(?:[.,]\d+)?")

ISSUE_TYPES = {
    "UNDERREPRESENTED_EVIDENCE",
    "MISSING_EVIDENCE",
    "TRANSFERABLE_STRENGTH",
    "DEVELOPMENT_GAP",
}

ISSUE_LABELS = {
    "UNDERREPRESENTED_EVIDENCE": "Underrepresented evidence",
    "MISSING_EVIDENCE": "Missing/unverified evidence",
    "TRANSFERABLE_STRENGTH": "Transferable strength",
    "DEVELOPMENT_GAP": "Development gap",
}

RATIONALE_CODES = {
    "EVIDENCE_DOCUMENTED",
    "CANDIDATE_SUPPLEMENTED",
    "PROJECT_DEMONSTRATED",
    "MARKET_REQUIREMENT",
    "EXPLICIT_LIMITATION",
    "MARKET_REQUIREMENT_AND_LIMITATION",
    "CANDIDATE_CONFIRMATION_REQUIRED",
}

RATIONALE_LABELS = {
    "EVIDENCE_DOCUMENTED": "Evidence documented",
    "CANDIDATE_SUPPLEMENTED": "Candidate-supplemented evidence",
    "PROJECT_DEMONSTRATED": "Project-demonstrated",
    "MARKET_REQUIREMENT": "Market requirement",
    "EXPLICIT_LIMITATION": "Explicit limitation",
    "MARKET_REQUIREMENT_AND_LIMITATION": "Market requirement plus explicit limitation",
    "CANDIDATE_CONFIRMATION_REQUIRED": "Candidate confirmation required",
}

ATS_DIMENSIONS = {
    "KEYWORD_TERMINOLOGY",
    "RESPONSIBILITIES_ACHIEVEMENTS",
    "STRUCTURE",
    "FORMATTING_PARSING",
}

ATS_FINDING_TYPES = {
    "KEYWORD_TERMINOLOGY": {
        "ALIGNED",
        "TERMINOLOGY_GAP",
        "PARTIAL_CONTEXT_LIMIT",
        "EVIDENCE_INSUFFICIENT",
        "AWAITING_CONFIRMATION",
    },
    "RESPONSIBILITIES_ACHIEVEMENTS": {
        "CLEAR",
        "VAGUE",
        "UNDERCOMMUNICATED_OUTCOME",
        "OUTCOME_EVIDENCE_INSUFFICIENT",
        "NEEDS_CONFIRMATION",
    },
    "STRUCTURE": {
        "CONSISTENT",
        "ORGANIZATION_OBSERVATION",
        "HEADING_CONSISTENCY_OBSERVATION",
        "BURIED_CONTENT_OBSERVATION",
        "REPETITION_OBSERVATION",
        "MIXED_CONTEXT_OBSERVATION",
        "NOT_ASSESSABLE",
    },
    "FORMATTING_PARSING": {
        "NOT_ASSESSABLE",
        "ASSESSED",
        "PARTIAL",
    },
}

CANDIDATE_SUPPORT_VALUES = {
    "SUPPORTED_DIRECT_EMPLOYMENT",
    "SUPPORTED_PROJECT_ONLY",
    "SUPPORTED_TRAINING_ONLY",
    "PARTIAL_CONTEXT_LIMIT",
    "EVIDENCE_INSUFFICIENT",
    "AWAITING_CONFIRMATION",
    "NOT_APPLICABLE",
}

ATS_BASIS_VALUES = {"EVALUATED_JOBS", "GENERAL_READABILITY_ONLY"}
ATS_INPUT_FORMAT_VALUES = {"PLAIN_TEXT", "DOCX", "PDF"}
ATS_SCHEMA_VERSION = "1"

CLAIM_REQUIRED_KEYS = {"claim_id", "text", "evidence_ids"}
CLAIM_ALLOWED_KEYS = CLAIM_REQUIRED_KEYS

ATS_ASSESSMENT_REQUIRED_KEYS = {
    "schema_version",
    "target_roles_or_specialisations",
    "requirement_evidence_ids",
    "basis",
    "input_format",
    "parser_tested",
    "findings",
}

ATS_ASSESSMENT_ALLOWED_KEYS = ATS_ASSESSMENT_REQUIRED_KEYS | {
    "document_inspection"
}

ATS_FINDING_REQUIRED_KEYS = {
    "finding_id",
    "dimension",
    "finding_type",
    "candidate_support",
    "candidate_confirmation_required",
    "confidence",
    "established_vs_inference",
}

ATS_FINDING_ALLOWED_KEYS = {
    "finding_id",
    "dimension",
    "finding_type",
    "requirement_evidence_ids",
    "resume_evidence_ids",
    "claims",
    "term_or_phrase",
    "section",
    "candidate_support",
    "candidate_confirmation_required",
    "candidate_confirmation_question",
    "confidence",
    "uncertainty",
    "established_vs_inference",
    "related_recommendation_ids",
}


class ResumeCoreError(ValueError):
    """Base error for the isolated Resume Intelligence core."""


class AnalysisValidationError(ResumeCoreError):
    """Raised when model output or validation rules are violated."""


@dataclass(frozen=True)
class EvidenceRecord:
    evidence_id: str
    claim_or_capability: str
    source_type: str
    source_reference: str
    source_location: str = ""
    classification: str = "DIRECTLY_DOCUMENTED"
    experience_context: str = "UNKNOWN"
    confidence: str = "Medium"
    uncertainty: str = ""
    candidate_confirmation_required: bool = False
    is_heading: bool = False


@dataclass(frozen=True)
class ClaimRecord:
    claim_id: str
    text: str
    evidence_ids: list[str]


@dataclass(frozen=True)
class RecommendationRecord:
    recommendation_id: str
    category: str
    priority: str
    relevant_section: str
    evidence_ids: list[str]
    issue_or_opportunity: str
    claims: list[ClaimRecord] = field(default_factory=list)
    suggested_wording: str = ""
    target_roles_or_specialisations: list[str] = field(default_factory=list)
    ats_market_relevance: str = ""
    requirement_evidence_ids: list[str] = field(default_factory=list)
    rationale: str = ""
    confidence: str = "Medium"
    uncertainty: str = ""
    candidate_confirmation_question: str = ""
    established_vs_inference: str = "ESTABLISHED"
    candidate_confirmation_required: bool = False
    gap_capability: str = ""


@dataclass(frozen=True)
class AtsFinding:
    finding_id: str
    dimension: str
    finding_type: str
    requirement_evidence_ids: list[str] = field(default_factory=list)
    resume_evidence_ids: list[str] = field(default_factory=list)
    claims: list[ClaimRecord] = field(default_factory=list)
    term_or_phrase: str = ""
    section: str = ""
    candidate_support: str = "EVIDENCE_INSUFFICIENT"
    candidate_confirmation_required: bool = False
    candidate_confirmation_question: str = ""
    confidence: str = "Medium"
    uncertainty: str = ""
    established_vs_inference: str = "ESTABLISHED"
    related_recommendation_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AtsAssessment:
    schema_version: str
    target_roles_or_specialisations: list[str]
    requirement_evidence_ids: list[str]
    basis: str
    input_format: str
    parser_tested: bool
    findings: list[AtsFinding]
    document_inspection: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class AnalysisResult:
    schema_version: str
    level: str
    candidate_id: str
    resume_reference: str
    evidence: list[EvidenceRecord]
    recommendations: list[RecommendationRecord]
    warnings: list[str]
    ats_assessment: AtsAssessment | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _candidate_data(candidate: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(candidate, Mapping):
        raise ResumeCoreError("candidate must be a mapping")
    if candidate.get("schema_version") != 1:
        raise ResumeCoreError("candidate must declare schema_version: 1")
    wrapped = candidate.get("candidate")
    if isinstance(wrapped, Mapping):
        return wrapped
    return candidate


def _allowed_targets(
    candidate: Mapping[str, Any],
    target_roles: Sequence[str] | None,
    adjacent_specialisations: Sequence[str] | None,
) -> list[str]:
    data = _candidate_data(candidate)
    interests = data.get("career_interests")
    if not isinstance(interests, Mapping):
        interests = {}

    if target_roles is None:
        roles = list(interests.get("roles") or [])
    else:
        roles = list(target_roles)
    if adjacent_specialisations is None:
        adjacent = list(interests.get("adjacent_specialisations") or [])
    else:
        adjacent = list(adjacent_specialisations)

    allowed: list[str] = []
    for value in roles + adjacent:
        if isinstance(value, str) and value.strip():
            cleaned = " ".join(value.strip().split())
            if cleaned not in allowed:
                allowed.append(cleaned)
    return allowed


def _next_id(records: Sequence[EvidenceRecord], prefix: str) -> str:
    count = sum(1 for record in records if record.evidence_id.startswith(f"{prefix}-"))
    return f"{prefix}-{count + 1:03d}"


def _add_evidence(
    records: list[EvidenceRecord],
    *,
    evidence_id: str,
    claim: str,
    source_type: str,
    source_reference: str,
    source_location: str = "",
    classification: str = "DIRECTLY_DOCUMENTED",
    experience_context: str = "UNKNOWN",
    confidence: str = "Medium",
    uncertainty: str = "",
    candidate_confirmation_required: bool = False,
    is_heading: bool = False,
) -> None:
    records.append(
        EvidenceRecord(
            evidence_id=evidence_id,
            claim_or_capability=claim,
            source_type=source_type,
            source_reference=source_reference,
            source_location=source_location,
            classification=classification,
            experience_context=experience_context,
            confidence=confidence,
            uncertainty=uncertainty,
            candidate_confirmation_required=candidate_confirmation_required,
            is_heading=is_heading,
        )
    )


def _add_profile_evidence(
    records: list[EvidenceRecord],
    data: Mapping[str, Any],
) -> None:
    source = "candidate profile"
    background = data.get("background")
    if not isinstance(background, Mapping):
        background = {}

    for entry in background.get("professional_history") or []:
        if not isinstance(entry, Mapping):
            continue
        organization = str(entry.get("organization") or "").strip()
        role = str(entry.get("role") or "").strip()
        start = str(entry.get("start_date") or "").strip()
        end = str(entry.get("end_date") or "").strip()
        parts = [part for part in (organization, role) if part]
        claim = "Employment: " + " — ".join(parts) if parts else "Employment entry"
        if start or end:
            claim += f" ({start}–{end})"
        _add_evidence(
            records,
            evidence_id=_next_id(records, "profile"),
            claim=claim,
            source_type="CANDIDATE_PROFILE",
            source_reference=f"{source}: background.professional_history",
            experience_context="EMPLOYMENT",
        )

        for item in entry.get("responsibilities") or []:
            if isinstance(item, str) and item.strip():
                _add_evidence(
                    records,
                    evidence_id=_next_id(records, "profile"),
                    claim=item.strip(),
                    source_type="CANDIDATE_PROFILE",
                    source_reference=f"{source}: background.professional_history.responsibilities",
                    experience_context="EMPLOYMENT",
                )
        for item in entry.get("achievements") or []:
            if isinstance(item, str) and item.strip():
                _add_evidence(
                    records,
                    evidence_id=_next_id(records, "profile"),
                    claim=item.strip(),
                    source_type="CANDIDATE_PROFILE",
                    source_reference=f"{source}: background.professional_history.achievements",
                    experience_context="EMPLOYMENT",
                )

    technical = data.get("technical_capabilities")
    if not isinstance(technical, Mapping):
        technical = {}

    for item in technical.get("skills") or []:
        if isinstance(item, str) and item.strip():
            _add_evidence(
                records,
                evidence_id=_next_id(records, "profile"),
                claim=f"Skill: {item.strip()}",
                source_type="CANDIDATE_PROFILE",
                source_reference=f"{source}: technical_capabilities.skills",
                experience_context="UNKNOWN",
            )

    for entry in technical.get("projects") or []:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("name") or "").strip()
        description = str(entry.get("description") or "").strip()
        claim = f"Project: {name}" if name else "Project entry"
        if description:
            claim += f" — {description}"
        _add_evidence(
            records,
            evidence_id=_next_id(records, "profile"),
            claim=claim,
            source_type="CANDIDATE_PROFILE",
            source_reference=f"{source}: technical_capabilities.projects",
            experience_context="PROJECT",
        )
        for item in entry.get("contributions") or []:
            if isinstance(item, str) and item.strip():
                _add_evidence(
                    records,
                    evidence_id=_next_id(records, "profile"),
                    claim=item.strip(),
                    source_type="CANDIDATE_PROFILE",
                    source_reference=f"{source}: technical_capabilities.projects.contributions",
                    experience_context="PROJECT",
                )

    for item in technical.get("certifications") or []:
        if isinstance(item, Mapping):
            name = str(item.get("name") or "").strip()
            issuer = str(item.get("issuer") or "").strip()
            claim = f"Certification: {name}" if name else "Certification entry"
            if issuer:
                claim += f" — {issuer}"
        elif isinstance(item, str) and item.strip():
            claim = f"Certification: {item.strip()}"
        else:
            continue
        _add_evidence(
            records,
            evidence_id=_next_id(records, "profile"),
            claim=claim,
            source_type="CANDIDATE_PROFILE",
            source_reference=f"{source}: technical_capabilities.certifications",
            experience_context="TRAINING",
        )

    supplementary = data.get("supplementary_information")
    if not isinstance(supplementary, Mapping):
        supplementary = {}

    for item in supplementary.get("internships") or []:
        if isinstance(item, str) and item.strip():
            _add_evidence(
                records,
                evidence_id=_next_id(records, "profile"),
                claim=item.strip(),
                source_type="CANDIDATE_PROFILE",
                source_reference=f"{source}: supplementary_information.internships",
                experience_context="EMPLOYMENT",
            )
    for item in supplementary.get("achievements") or []:
        if isinstance(item, str) and item.strip():
            _add_evidence(
                records,
                evidence_id=_next_id(records, "profile"),
                claim=item.strip(),
                source_type="CANDIDATE_PROFILE",
                source_reference=f"{source}: supplementary_information.achievements",
                experience_context="UNKNOWN",
            )
    for item in supplementary.get("transferable_skills") or []:
        if isinstance(item, str) and item.strip():
            _add_evidence(
                records,
                evidence_id=_next_id(records, "profile"),
                claim=f"Transferable skill: {item.strip()}",
                source_type="CANDIDATE_PROFILE",
                source_reference=f"{source}: supplementary_information.transferable_skills",
                experience_context="TRANSFERABLE",
            )
    for item in supplementary.get("additional_experience") or []:
        if isinstance(item, str) and item.strip():
            _add_evidence(
                records,
                evidence_id=_next_id(records, "profile"),
                claim=item.strip(),
                source_type="CANDIDATE_PROFILE",
                source_reference=f"{source}: supplementary_information.additional_experience",
                experience_context="EMPLOYMENT",
            )

    for gap in background.get("career_gaps") or []:
        if not isinstance(gap, Mapping):
            continue
        start = str(gap.get("start_date") or "").strip()
        end = str(gap.get("end_date") or "").strip()
        reason = str(gap.get("reason") or "").strip()
        activities = gap.get("activities") or []
        activity_text = "; ".join(str(item) for item in activities if isinstance(item, str))
        claim = "Career gap"
        if start or end:
            claim += f" ({start}–{end})"
        if reason:
            claim += f" — {reason}"
        if activity_text:
            claim += f" — {activity_text}"
        _add_evidence(
            records,
            evidence_id=_next_id(records, "profile"),
            claim=claim,
            source_type="CANDIDATE_PROFILE",
            source_reference=f"{source}: background.career_gaps",
            experience_context="UNKNOWN",
            candidate_confirmation_required=True,
            uncertainty="Career-gap context may affect interpretation; candidate confirmation may be required.",
        )


def _resume_section(line: str) -> str:
    normalized = re.sub(r"\s+", " ", line.strip().lower().rstrip(":"))
    return normalized if normalized in _RESUME_SECTIONS else ""


def _resume_context(section: str) -> str:
    return _SECTION_CONTEXTS.get(section, "UNKNOWN")


def _strip_bullet(line: str) -> str:
    return re.sub(r"^[-*•]\s+", "", line.strip())


def _add_resume_evidence(
    records: list[EvidenceRecord],
    resume_text: str,
    source_reference: str,
) -> None:
    current_section = "UNKNOWN"
    for line_number, raw_line in enumerate(resume_text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        if set(line) <= {"-", "="} and len(line) >= 3:
            continue
        section = _resume_section(line)
        if section:
            current_section = section
            _add_evidence(
                records,
                evidence_id=_next_id(records, "resume"),
                claim=line,
                source_type="RESUME",
                source_reference=source_reference,
                source_location=f"line {line_number}",
                classification="DIRECTLY_DOCUMENTED",
                experience_context="UNKNOWN",
                confidence="High",
                is_heading=True,
            )
            continue

        content = _strip_bullet(line)
        if not content:
            continue
        lower = content.lower()
        uncertain = any(
            marker in lower
            for marker in (
                "approximately",
                "around ",
                "likely",
                "maybe",
                "possibly",
                "expected",
                "may ",
                "might ",
            )
        )
        classification = "AWAITING_CONFIRMATION" if uncertain else "DIRECTLY_DOCUMENTED"
        confidence = "Low" if uncertain else "High"
        uncertainty = (
            "Ambiguous or approximate wording; candidate confirmation may be required."
            if uncertain
            else ""
        )
        _add_evidence(
            records,
            evidence_id=_next_id(records, "resume"),
            claim=content,
            source_type="RESUME",
            source_reference=source_reference,
            source_location=f"line {line_number}",
            classification=classification,
            experience_context=_resume_context(current_section),
            confidence=confidence,
            uncertainty=uncertainty,
            candidate_confirmation_required=uncertain,
        )


def _add_opportunity_evidence(
    records: list[EvidenceRecord],
    opportunities: Sequence[Mapping[str, Any]],
) -> None:
    for index, opportunity in enumerate(opportunities, 1):
        if not isinstance(opportunity, Mapping):
            raise ResumeCoreError(f"opportunities[{index - 1}] must be a mapping")
        title = str(opportunity.get("job_title") or opportunity.get("title") or f"Opportunity {index}").strip()
        company = str(opportunity.get("company") or "").strip()
        source_reference = f"{title} @ {company}" if company else title
        market_kind = str(
            opportunity.get("source_type") or opportunity.get("kind") or ""
        ).strip().lower()
        source_type = "MARKET_REQUIREMENT" if market_kind in {"market", "market_requirement", "market_requirements"} else "JOB_DESCRIPTION"
        research = opportunity.get("research")
        research_metadata = research if isinstance(research, Mapping) else None
        source_reference = (
            str(research_metadata.get("source_reference"))
            if research_metadata and research_metadata.get("source_reference")
            else f"{title} @ {company}" if company else title
        )
        classification = (
            str(research_metadata.get("classification"))
            if research_metadata and research_metadata.get("classification")
            else "DIRECTLY_DOCUMENTED"
        )
        uncertainty = (
            str(research_metadata.get("uncertainty"))
            if research_metadata and research_metadata.get("uncertainty")
            else "Employer/market expectation, not candidate evidence."
        )
        requirements = opportunity.get("requirements")
        if not isinstance(requirements, list) or not requirements:
            description = str(opportunity.get("description") or "")
            requirements = [
                line.strip(" -*•\t")
                for line in description.splitlines()
                if line.strip()
            ]
        for requirement_index, requirement in enumerate(requirements, 1):
            if not isinstance(requirement, str) or not requirement.strip():
                continue
            requirement = requirement.strip()
            prefix = "Market requirement" if source_type == "MARKET_REQUIREMENT" else "Requires"
            _add_evidence(
                records,
                evidence_id=_next_id(records, "job"),
                claim=f"{prefix}: {requirement}",
                source_type=source_type,
                source_reference=source_reference,
                source_location=f"requirement {requirement_index}",
                classification=classification,
                experience_context="UNKNOWN",
                confidence="Medium",
                uncertainty=uncertainty,
            )


def build_evidence(
    candidate: Mapping[str, Any],
    resume_text: str,
    opportunities: Sequence[Mapping[str, Any]] = (),
) -> list[EvidenceRecord]:
    """Build the deterministic evidence inventory from explicit inputs."""

    if not isinstance(candidate, Mapping):
        raise ResumeCoreError("candidate must be a mapping")
    if not isinstance(resume_text, str):
        raise ResumeCoreError("resume_text must be a string")

    data = _candidate_data(candidate)
    if isinstance(data.get("resume"), Mapping):
        resume_reference = str(data["resume"].get("file_id") or "resume.txt")
    else:
        resume_reference = "resume.txt"

    evidence: list[EvidenceRecord] = []
    _add_resume_evidence(evidence, resume_text, resume_reference)
    _add_profile_evidence(evidence, data)
    _add_opportunity_evidence(evidence, opportunities)
    return evidence


def _numeric_tokens(text: str) -> tuple[str, ...]:
    return tuple(sorted(_NUMERIC_RE.findall(text)))


def _conflict_key(text: str) -> str:
    normalized = _NUMERIC_RE.sub("<N>", text.lower())
    return re.sub(r"[^\w\s<>]+", " ", normalized).strip()


def _find_numeric_conflicts(
    evidence: Sequence[EvidenceRecord],
) -> list[tuple[list[str], str]]:
    groups: dict[str, list[EvidenceRecord]] = {}
    for record in evidence:
        groups.setdefault(_conflict_key(record.claim_or_capability), []).append(record)

    conflicts: list[tuple[list[str], str]] = []
    for key, records in groups.items():
        signatures = {_numeric_tokens(record.claim_or_capability) for record in records}
        if len(signatures) > 1:
            ids = [record.evidence_id for record in records]
            conflicts.append(
                (ids, f"Conflicting numeric values across sources for: {key}")
            )
    return conflicts


def _build_prompt(
    evidence: Sequence[EvidenceRecord],
    allowed_targets: Sequence[str],
    input_format: str = "PLAIN_TEXT",
    document_structure: Mapping[str, Any] | None = None,
    level: str = LEVEL,
) -> str:
    evidence_json = json.dumps(
        [asdict(record) for record in evidence],
        indent=2,
        sort_keys=True,
    )
    targets = "\n".join(f"- {target}" for target in allowed_targets) or "- (none)"
    if input_format == "PLAIN_TEXT":
        document_prompt = ""
        format_schema = (
            "- input_format: PLAIN_TEXT (this core only accepts plain text)"
        )
        formatting_types = "- FORMATTING_PARSING: NOT_ASSESSABLE only"
        formatting_rule = (
            "17. For FORMATTING_PARSING, plain-text input must include a "
            "NOT_ASSESSABLE finding with no evidence, claims, or recommendation "
            "links; candidate_support must be NOT_APPLICABLE. Never claim "
            "parser testing, visual layout, columns, tables, headers/footers, "
            "typography, or an actual ATS parse."
        )
        final_rule = (
            "21. Include an assessment for each of the four dimensions. "
            "Use NOT_ASSESSABLE for structure or formatting when the input "
            "does not permit assessment; plain text must include a "
            "FORMATTING_PARSING NOT_ASSESSABLE finding."
        )
    else:
        structure_json = json.dumps(
            document_structure or {},
            indent=2,
            sort_keys=True,
        )
        document_prompt = (
            "\nDocument structure inspection (input format: "
            f"{input_format});\n{structure_json}\n\n"
            "Use this metadata for STRUCTURE and FORMATTING_PARSING "
            "observations only. It is not an ATS parser result. Do not "
            "claim visual details that are not present in the metadata.\n"
        )
        format_schema = (
            f"- input_format: {input_format} (extracted document; "
            "structure metadata supplied)"
        )
        formatting_types = (
            "- FORMATTING_PARSING: ASSESSED or PARTIAL when the supplied "
            "structure/metadata permits inspection; NOT_ASSESSABLE only if "
            "inspection data is absent"
        )
        formatting_rule = (
            "17. For DOCX/PDF input, include a FORMATTING_PARSING finding of "
            "type ASSESSED or PARTIAL when the supplied structure/metadata "
            "permits inspection. It must use candidate_support NOT_APPLICABLE "
            "and no claims, evidence IDs, or recommendation links. Its "
            "uncertainty must state: Document inspection only; no ATS parser "
            "was run. Never claim parser testing, visual details not present "
            "in the metadata, or an actual ATS parse. For PLAIN_TEXT, use "
            "NOT_ASSESSABLE with no evidence, claims, or recommendation links."
        )
        final_rule = (
            "21. Include an assessment for each of the four dimensions. "
            "Use NOT_ASSESSABLE only when the input does not permit assessment; "
            "DOCX/PDF with structure metadata must include an ASSESSED or "
            "PARTIAL FORMATTING_PARSING finding."
        )
    if level not in {LEVEL, LEVEL_2}:
        raise ValueError(f"unsupported analysis level: {level!r}")
    level_specific = ""
    if level == LEVEL_2:
        level_specific = (
            "22. Level 2 evidence may include verified market research. "
            "MARKET_REQUIREMENT records marked EXTERNALLY_VERIFIED are verified "
            "market expectations, not candidate evidence. Model inferences and "
            "unanswered questions must not be presented as established facts. "
            "Market research is not a recommendation category, does not create a "
            "fifth ATS category, and does not relax any candidate-evidence rule."
        )
    return f"""You are the {level} Resume Intelligence analysis core.

Use only the evidence records below. Do not create, invent, or modify evidence.
Return one JSON object with exactly these keys:
{{"schema_version": "{SCHEMA_VERSION}", "recommendations": [...], "ats": {{...}}}}

The `ats` object is a separate cross-cutting assessment, not a recommendation category:
- schema_version: "1"
- target_roles_or_specialisations: non-empty array; every value must be in the allowed list below
- requirement_evidence_ids: job/market evidence IDs used for ATS scope; may be empty for general-readability-only assessment
- basis: EVALUATED_JOBS or GENERAL_READABILITY_ONLY
- input_format: {format_schema}
- parser_tested: false (do not claim parser testing)
{document_prompt}- findings: non-empty array; each finding contains:
  - finding_id: stable non-empty string
  - dimension: KEYWORD_TERMINOLOGY, RESPONSIBILITIES_ACHIEVEMENTS, STRUCTURE, or FORMATTING_PARSING
  - finding_type: dimension-specific value listed below
  - requirement_evidence_ids: job/market evidence IDs; required for keyword findings
  - resume_evidence_ids: candidate/resume/profile evidence IDs
  - claims: optional array of claim objects with exactly claim_id, text, and evidence_ids. Each text must be a verbatim quote from exactly one referenced evidence record. Claims are the only factual content. Leave claims empty for NOT_ASSESSABLE, EVIDENCE_INSUFFICIENT, or AWAITING_CONFIRMATION findings; any included claim must still be verbatim.
  - term_or_phrase: keyword dimension only; must appear in requirement evidence
  - section: structure dimension only; must be an observed heading in resume evidence
  - candidate_support: SUPPORTED_DIRECT_EMPLOYMENT, SUPPORTED_PROJECT_ONLY, SUPPORTED_TRAINING_ONLY, PARTIAL_CONTEXT_LIMIT, EVIDENCE_INSUFFICIENT, AWAITING_CONFIRMATION, or NOT_APPLICABLE
  - candidate_confirmation_required: boolean
  - candidate_confirmation_question: required when candidate_confirmation_required is true
  - confidence: High, Medium, or Low
  - uncertainty: optional uncertainty text
  - established_vs_inference: ESTABLISHED, INFERRED, or MIXED
  - related_recommendation_ids: optional existing recommendation IDs
  - document_inspection: optional for DOCX/PDF; include input_format, inspected true, parser_tested false, the supplied structure metadata, and limitations stating document inspection only and no ATS parser was run. Omit for PLAIN_TEXT.

Allowed finding_type values:
- KEYWORD_TERMINOLOGY: ALIGNED, TERMINOLOGY_GAP, PARTIAL_CONTEXT_LIMIT, EVIDENCE_INSUFFICIENT, AWAITING_CONFIRMATION
- RESPONSIBILITIES_ACHIEVEMENTS: CLEAR, VAGUE, UNDERCOMMUNICATED_OUTCOME, OUTCOME_EVIDENCE_INSUFFICIENT, NEEDS_CONFIRMATION
- STRUCTURE: CONSISTENT, ORGANIZATION_OBSERVATION, HEADING_CONSISTENCY_OBSERVATION, BURIED_CONTENT_OBSERVATION, REPETITION_OBSERVATION, MIXED_CONTEXT_OBSERVATION, NOT_ASSESSABLE
- FORMATTING_PARSING: {formatting_types}

Each recommendation must contain exactly these keys:
- recommendation_id: stable non-empty string
- category: one of UNDERREPRESENTED_EXPERIENCE, UNVERIFIED_MISSING_EVIDENCE, TRANSFERABLE_STRENGTHS, DEVELOPMENT_GAP
- priority: HIGH, MEDIUM, or DEVELOPMENT_OPPORTUNITY
- relevant_section: resume section or location
- evidence_ids: non-empty array of valid evidence IDs from the evidence records
- issue_or_opportunity: controlled issue-type code: UNDERREPRESENTED_EVIDENCE, MISSING_EVIDENCE, TRANSFERABLE_STRENGTH, or DEVELOPMENT_GAP. Do not put prose here.
- claims: non-empty array of claim objects, each with exactly claim_id, text, and evidence_ids. text must be a verbatim quote from exactly one evidence record referenced by the claim. Do not paraphrase, summarize, or combine records. Claims are the only factual content.
- suggested_wording: optional; must be a verbatim quote from a single candidate/resume/profile evidence record. Leave empty for UNVERIFIED_MISSING_EVIDENCE and DEVELOPMENT_GAP.
- target_roles_or_specialisations: non-empty array; every value must be in the allowed list below
- ats_market_relevance: optional; comma/semicolon-separated keywords only when supported by requirement evidence
- requirement_evidence_ids: optional array of job/market evidence IDs; required for DEVELOPMENT_GAP and when ats_market_relevance is non-empty
- rationale: one controlled rationale code: EVIDENCE_DOCUMENTED, CANDIDATE_SUPPLEMENTED, PROJECT_DEMONSTRATED, MARKET_REQUIREMENT, EXPLICIT_LIMITATION, MARKET_REQUIREMENT_AND_LIMITATION, or CANDIDATE_CONFIRMATION_REQUIRED. Do not put prose here.
- gap_capability: required for DEVELOPMENT_GAP; the specific capability the gap concerns
- confidence: High, Medium, or Low
- uncertainty: optional uncertainty text
- candidate_confirmation_question: required when candidate_confirmation_required is true
- established_vs_inference: ESTABLISHED, INFERRED, or MIXED
- candidate_confirmation_required: boolean

Rules:
1. Every factual recommendation must reference supplied evidence IDs. Unknown IDs are invalid.
2. Every factual statement must appear in claims and must be a verbatim quote from the referenced evidence. Do not put factual prose in issue_or_opportunity or rationale. Do not combine records in one claim.
3. Distinguish established fact from inference. Use ESTABLISHED only when all referenced evidence is directly documented, candidate-supplemented, project-demonstrated, or externally verified and no inference is required. Otherwise use INFERRED or MIXED.
4. For UNVERIFIED_MISSING_EVIDENCE, leave suggested_wording empty, set candidate_confirmation_required true, provide a candidate_confirmation_question, and do not use ESTABLISHED.
5. For DEVELOPMENT_GAP, require gap_capability, at least one job/market requirement evidence, and at least one candidate/resume/profile evidence that explicitly states absence or a limitation for that same capability. Do not treat missing documentation, an omitted skill, or an unrelated statement as proof that the candidate lacks the capability. If only missing evidence exists, use UNVERIFIED_MISSING_EVIDENCE or omit the recommendation.
6. For TRANSFERABLE_STRENGTHS, stay within the chosen career field and evidence-supported adjacent specialisations. Do not recommend unrelated fields.
7. suggested_wording must be a verbatim quote from a single candidate/resume/profile evidence record. Do not paraphrase, combine records, add achievements, dates, or metrics, or introduce stronger language.
8. ATS/market keywords in ats_market_relevance must appear in the referenced requirement evidence.
9. Do not invent achievements, dates, metrics, qualifications, or responsibilities.
10. If the evidence does not justify a recommendation, return an empty recommendations array. Do not fill the report with edits.
11. Return valid JSON only. Do not return markdown, code fences, or prose.
12. ATS findings are separate from recommendation categories. Do not create a fifth recommendation category; use related_recommendation_ids only to link an ATS observation to an existing recommendation.
13. Use SUPPORTED_DIRECT_EMPLOYMENT only when all cited candidate evidence is direct employment. Use SUPPORTED_PROJECT_ONLY only when all is project-only; SUPPORTED_TRAINING_ONLY only when all is training-only; PARTIAL_CONTEXT_LIMIT for mixed/unknown/education/transferable contexts. Do not treat project or training evidence as direct employment.
14. For KEYWORD_TERMINOLOGY, the term must appear in requirement evidence. ALIGNED and PARTIAL_CONTEXT_LIMIT require candidate evidence containing the term. TERMINOLOGY_GAP requires candidate capability evidence but not the missing term, must be inferred or mixed, and requires a candidate-confirmation question. EVIDENCE_INSUFFICIENT must not cite candidate evidence and requires a candidate-confirmation question. Missing terminology is a terminology gap only; it is not a development gap or a skills-gap proof.
15. For RESPONSIBILITIES_ACHIEVEMENTS, cite resume evidence. An unmentioned outcome is OUTCOME_EVIDENCE_INSUFFICIENT or NEEDS_CONFIRMATION, not proof that the candidate lacks the experience or a DEVELOPMENT_GAP. Do not invent metrics, dates, responsibilities, or stronger claims.
16. For STRUCTURE, use explicit section observations only when headings are present; the section must be an observed heading in resume evidence. If headings are absent, ambiguous, or the input is partial, use NOT_ASSESSABLE with no evidence or claims. Do not infer visual layout or page organization.
17. {formatting_rule}
18. Inferred, evidence-insufficient, awaiting-confirmation, and needs-confirmation findings require candidate_confirmation_required true and a candidate_confirmation_question.
19. Do not return an ATS score, screening probability, passing guarantee, or parser claim.
20. Preserve all existing recommendation safeguards and evidence rules above. The ats object is the cross-cutting assessment; ats_market_relevance remains optional and candidate-supported only.
21. {final_rule}
22. {level_specific}

Allowed target roles/specialisations:
{targets}

Evidence records:
{evidence_json}
"""


def _parse_completion(completion: Mapping[str, Any]) -> dict[str, Any]:
    content = completion.get("content")
    if not isinstance(content, str) or not content.strip():
        raise AnalysisValidationError("model completion must contain non-empty string content")
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AnalysisValidationError(f"model output is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise AnalysisValidationError("model output must be a JSON object")
    if set(data) != {"schema_version", "recommendations", "ats"}:
        raise AnalysisValidationError(
            "model output must contain exactly schema_version, recommendations, and ats"
        )
    if data["schema_version"] != SCHEMA_VERSION:
        raise AnalysisValidationError(
            f"model output schema_version must be {SCHEMA_VERSION!r}"
        )
    if not isinstance(data["recommendations"], list):
        raise AnalysisValidationError("model output recommendations must be an array")
    return data


def _string_list(value: Any, label: str, *, allow_empty: bool = True) -> list[str]:
    if not isinstance(value, list):
        raise AnalysisValidationError(f"{label} must be an array")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise AnalysisValidationError(f"{label} must contain non-empty strings")
        cleaned = " ".join(item.strip().split())
        if cleaned not in result:
            result.append(cleaned)
    if not result and not allow_empty:
        raise AnalysisValidationError(f"{label} must not be empty")
    return result


def _text_value(
    raw: Mapping[str, Any],
    key: str,
    index: int,
    *,
    default: str = "",
) -> str:
    value = raw.get(key, default)
    if not isinstance(value, str):
        raise AnalysisValidationError(
            f"recommendations[{index}].{key} must be a string"
        )
    return value


def _parse_claims(
    raw: Mapping[str, Any],
    index: int,
    *,
    label: str = "recommendations",
) -> list[ClaimRecord]:
    prefix = f"{label}[{index}]"
    claims_raw = raw["claims"]
    if not isinstance(claims_raw, list):
        raise AnalysisValidationError(f"{prefix}.claims must be an array")
    claims: list[ClaimRecord] = []
    seen_claim_ids: set[str] = set()
    for claim_index, claim_raw in enumerate(claims_raw, 1):
        if not isinstance(claim_raw, Mapping):
            raise AnalysisValidationError(f"{prefix}.claims[{claim_index}] must be an object")
        unknown = set(claim_raw) - CLAIM_ALLOWED_KEYS
        if unknown:
            raise AnalysisValidationError(
                f"{prefix}.claims[{claim_index}] has unknown keys: {sorted(unknown)}"
            )
        missing = CLAIM_REQUIRED_KEYS - set(claim_raw)
        if missing:
            raise AnalysisValidationError(
                f"{prefix}.claims[{claim_index}] missing keys: {sorted(missing)}"
            )
        claim_id = claim_raw["claim_id"]
        if not isinstance(claim_id, str) or not claim_id.strip():
            raise AnalysisValidationError(
                f"{prefix}.claims[{claim_index}].claim_id must be a non-empty string"
            )
        cleaned_claim_id = " ".join(claim_id.strip().split())
        if cleaned_claim_id in seen_claim_ids:
            raise AnalysisValidationError(
                f"{prefix}.claims contains duplicate claim_id: {cleaned_claim_id!r}"
            )
        seen_claim_ids.add(cleaned_claim_id)
        text = claim_raw["text"]
        if not isinstance(text, str) or not text.strip():
            raise AnalysisValidationError(
                f"{prefix}.claims[{claim_index}].text must be a non-empty string"
            )
        evidence_ids = _string_list(
            claim_raw["evidence_ids"],
            f"{prefix}.claims[{claim_index}].evidence_ids",
            allow_empty=False,
        )
        claims.append(
            ClaimRecord(
                claim_id=cleaned_claim_id,
                text=" ".join(text.strip().split()),
                evidence_ids=evidence_ids,
            )
        )
    if not claims:
        raise AnalysisValidationError(f"{prefix}.claims must not be empty")
    return claims


def _parse_ats_finding(raw: Mapping[str, Any], index: int) -> AtsFinding:
    prefix = f"ats_findings[{index}]"
    if not isinstance(raw, Mapping):
        raise AnalysisValidationError(f"{prefix} must be an object")
    unknown = set(raw) - ATS_FINDING_ALLOWED_KEYS
    if unknown:
        raise AnalysisValidationError(
            f"{prefix} has unknown keys: {sorted(unknown)}"
        )
    missing = ATS_FINDING_REQUIRED_KEYS - set(raw)
    if missing:
        raise AnalysisValidationError(f"{prefix} missing keys: {sorted(missing)}")

    def text(key: str, default: str = "") -> str:
        value = raw.get(key, default)
        if not isinstance(value, str):
            raise AnalysisValidationError(f"{prefix}.{key} must be a string")
        return value

    finding_id_raw = raw["finding_id"]
    if not isinstance(finding_id_raw, str) or not finding_id_raw.strip():
        raise AnalysisValidationError(f"{prefix}.finding_id must be a non-empty string")
    finding_id = " ".join(finding_id_raw.strip().split())
    dimension = raw["dimension"]
    if not isinstance(dimension, str) or dimension not in ATS_DIMENSIONS:
        raise AnalysisValidationError(f"{prefix}.dimension is invalid")
    finding_type = raw["finding_type"]
    if not isinstance(finding_type, str) or finding_type not in ATS_FINDING_TYPES[dimension]:
        raise AnalysisValidationError(f"{prefix}.finding_type is invalid for dimension")
    candidate_support = raw["candidate_support"]
    if not isinstance(candidate_support, str) or candidate_support not in CANDIDATE_SUPPORT_VALUES:
        raise AnalysisValidationError(f"{prefix}.candidate_support is invalid")
    if not isinstance(raw["candidate_confirmation_required"], bool):
        raise AnalysisValidationError(f"{prefix}.candidate_confirmation_required must be boolean")
    confidence = raw["confidence"]
    if not isinstance(confidence, str) or confidence not in CONFIDENCE_VALUES:
        raise AnalysisValidationError(f"{prefix}.confidence is invalid")
    established = raw["established_vs_inference"]
    if not isinstance(established, str) or established not in ESTABLISHED_VS_INFERENCE:
        raise AnalysisValidationError(f"{prefix}.established_vs_inference is invalid")

    claims_raw = raw.get("claims", [])
    if not isinstance(claims_raw, list):
        raise AnalysisValidationError(f"{prefix}.claims must be an array")
    claims: list[ClaimRecord] = []
    seen_claim_ids: set[str] = set()
    for claim_index, claim_raw in enumerate(claims_raw, 1):
        if not isinstance(claim_raw, Mapping):
            raise AnalysisValidationError(f"{prefix}.claims[{claim_index}] must be an object")
        unknown = set(claim_raw) - CLAIM_ALLOWED_KEYS
        if unknown:
            raise AnalysisValidationError(
                f"{prefix}.claims[{claim_index}] has unknown keys: {sorted(unknown)}"
            )
        missing = CLAIM_REQUIRED_KEYS - set(claim_raw)
        if missing:
            raise AnalysisValidationError(
                f"{prefix}.claims[{claim_index}] missing keys: {sorted(missing)}"
            )
        claim_id = claim_raw["claim_id"]
        if not isinstance(claim_id, str) or not claim_id.strip():
            raise AnalysisValidationError(
                f"{prefix}.claims[{claim_index}].claim_id must be a non-empty string"
            )
        cleaned_claim_id = " ".join(claim_id.strip().split())
        if cleaned_claim_id in seen_claim_ids:
            raise AnalysisValidationError(
                f"{prefix}.claims contains duplicate claim_id: {cleaned_claim_id!r}"
            )
        seen_claim_ids.add(cleaned_claim_id)
        claim_text = claim_raw["text"]
        if not isinstance(claim_text, str) or not claim_text.strip():
            raise AnalysisValidationError(
                f"{prefix}.claims[{claim_index}].text must be a non-empty string"
            )
        claim_evidence_ids = _string_list(
            claim_raw["evidence_ids"],
            f"{prefix}.claims[{claim_index}].evidence_ids",
            allow_empty=False,
        )
        claims.append(
            ClaimRecord(
                claim_id=cleaned_claim_id,
                text=" ".join(claim_text.strip().split()),
                evidence_ids=claim_evidence_ids,
            )
        )

    return AtsFinding(
        finding_id=finding_id,
        dimension=dimension,
        finding_type=finding_type,
        requirement_evidence_ids=_string_list(
            raw.get("requirement_evidence_ids", []),
            f"{prefix}.requirement_evidence_ids",
        ),
        resume_evidence_ids=_string_list(
            raw.get("resume_evidence_ids", []),
            f"{prefix}.resume_evidence_ids",
        ),
        claims=claims,
        term_or_phrase=text("term_or_phrase"),
        section=text("section"),
        candidate_support=candidate_support,
        candidate_confirmation_required=raw["candidate_confirmation_required"],
        candidate_confirmation_question=text("candidate_confirmation_question"),
        confidence=confidence,
        uncertainty=text("uncertainty"),
        established_vs_inference=established,
        related_recommendation_ids=_string_list(
            raw.get("related_recommendation_ids", []),
            f"{prefix}.related_recommendation_ids",
        ),
    )


def _parse_ats(raw: Mapping[str, Any]) -> AtsAssessment:
    if not isinstance(raw, Mapping):
        raise AnalysisValidationError("ats must be an object")
    unknown = set(raw) - ATS_ASSESSMENT_ALLOWED_KEYS
    if unknown:
        raise AnalysisValidationError(f"ats has unknown keys: {sorted(unknown)}")
    missing = ATS_ASSESSMENT_REQUIRED_KEYS - set(raw)
    if missing:
        raise AnalysisValidationError(f"ats missing keys: {sorted(missing)}")
    if raw["schema_version"] != ATS_SCHEMA_VERSION:
        raise AnalysisValidationError(
            f"ats.schema_version must be {ATS_SCHEMA_VERSION!r}"
        )
    if not isinstance(raw["target_roles_or_specialisations"], list):
        raise AnalysisValidationError("ats.target_roles_or_specialisations must be an array")
    if not isinstance(raw["requirement_evidence_ids"], list):
        raise AnalysisValidationError("ats.requirement_evidence_ids must be an array")
    if not isinstance(raw["findings"], list):
        raise AnalysisValidationError("ats.findings must be an array")
    if not isinstance(raw["parser_tested"], bool):
        raise AnalysisValidationError("ats.parser_tested must be a boolean")
    basis = raw["basis"]
    if not isinstance(basis, str) or basis not in ATS_BASIS_VALUES:
        raise AnalysisValidationError("ats.basis is invalid")
    input_format = raw["input_format"]
    if not isinstance(input_format, str) or input_format not in ATS_INPUT_FORMAT_VALUES:
        raise AnalysisValidationError(
            "ats.input_format must be PLAIN_TEXT, DOCX or PDF"
        )
    document_inspection = raw.get("document_inspection")
    if document_inspection is not None and not isinstance(
        document_inspection, Mapping
    ):
        raise AnalysisValidationError(
            "ats.document_inspection must be an object when present"
        )

    findings = [_parse_ats_finding(raw_finding, index) for index, raw_finding in enumerate(raw["findings"], 1)]
    return AtsAssessment(
        schema_version=ATS_SCHEMA_VERSION,
        target_roles_or_specialisations=_string_list(
            raw["target_roles_or_specialisations"],
            "ats.target_roles_or_specialisations",
            allow_empty=False,
        ),
        requirement_evidence_ids=_string_list(
            raw["requirement_evidence_ids"],
            "ats.requirement_evidence_ids",
        ),
        basis=basis,
        input_format=input_format,
        parser_tested=raw["parser_tested"],
        findings=findings,
        document_inspection=dict(document_inspection)
        if document_inspection is not None
        else None,
    )


def _parse_recommendations(payload: Mapping[str, Any]) -> list[RecommendationRecord]:
    recommendations: list[RecommendationRecord] = []
    for index, raw in enumerate(payload["recommendations"], 1):
        if not isinstance(raw, Mapping):
            raise AnalysisValidationError(f"recommendations[{index}] must be an object")
        unknown = set(raw) - RECOMMENDATION_ALLOWED_KEYS
        if unknown:
            raise AnalysisValidationError(
                f"recommendations[{index}] has unknown keys: {sorted(unknown)}"
            )
        missing = RECOMMENDATION_REQUIRED_KEYS - set(raw)
        if missing:
            raise AnalysisValidationError(
                f"recommendations[{index}] missing keys: {sorted(missing)}"
            )

        recommendation_id = raw["recommendation_id"]
        if not isinstance(recommendation_id, str) or not recommendation_id.strip():
            raise AnalysisValidationError(
                f"recommendations[{index}].recommendation_id must be a non-empty string"
            )
        if not isinstance(raw["candidate_confirmation_required"], bool):
            raise AnalysisValidationError(
                f"recommendations[{index}].candidate_confirmation_required must be a boolean"
            )

        evidence_ids = _string_list(
            raw["evidence_ids"],
            f"recommendations[{index}].evidence_ids",
            allow_empty=True,
        )
        requirement_evidence_ids = _string_list(
            raw.get("requirement_evidence_ids", []),
            f"recommendations[{index}].requirement_evidence_ids",
        )
        target_roles = _string_list(
            raw.get("target_roles_or_specialisations", []),
            f"recommendations[{index}].target_roles_or_specialisations",
            allow_empty=False,
        )
        claims = _parse_claims(raw, index)

        recommendations.append(
            RecommendationRecord(
                recommendation_id=recommendation_id.strip(),
                category=_text_value(raw, "category", index),
                priority=_text_value(raw, "priority", index),
                relevant_section=_text_value(raw, "relevant_section", index),
                evidence_ids=evidence_ids,
                issue_or_opportunity=_text_value(raw, "issue_or_opportunity", index),
                claims=claims,
                suggested_wording=_text_value(raw, "suggested_wording", index),
                target_roles_or_specialisations=target_roles,
                ats_market_relevance=_text_value(
                    raw, "ats_market_relevance", index
                ),
                requirement_evidence_ids=requirement_evidence_ids,
                rationale=_text_value(raw, "rationale", index),
                confidence=_text_value(raw, "confidence", index),
                uncertainty=_text_value(raw, "uncertainty", index),
                candidate_confirmation_question=_text_value(
                    raw, "candidate_confirmation_question", index
                ),
                established_vs_inference=_text_value(
                    raw, "established_vs_inference", index
                ),
                candidate_confirmation_required=raw[
                    "candidate_confirmation_required"
                ],
                gap_capability=_text_value(raw, "gap_capability", index),
            )
        )
    return recommendations


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise AnalysisValidationError(message)


def _norm(text: str) -> str:
    return " ".join(text.lower().replace("_", " ").split())


def _validate_evidence_record(record: EvidenceRecord) -> None:
    _require(bool(record.evidence_id.strip()), "evidence_id must be non-empty")
    _require(bool(record.claim_or_capability.strip()), "claim_or_capability must be non-empty")
    _require(record.source_type in SOURCE_TYPES, f"invalid source_type: {record.source_type!r}")
    _require(bool(record.source_reference.strip()), "source_reference must be non-empty")
    _require(record.classification in CLASSIFICATIONS, f"invalid classification: {record.classification!r}")
    _require(record.experience_context in EXPERIENCE_CONTEXTS, f"invalid experience_context: {record.experience_context!r}")
    _require(record.confidence in CONFIDENCE_VALUES, f"invalid confidence: {record.confidence!r}")
    _require(isinstance(record.candidate_confirmation_required, bool), "candidate_confirmation_required must be boolean")


def _explicit_lack_marker(claim: str) -> bool:
    lower = claim.lower()
    meta_markers = (
        "not mentioned",
        "not in the resume",
        "not in this resume",
        "no evidence",
        "no record",
        "not documented",
    )
    if any(marker in lower for marker in meta_markers):
        return False
    markers = (
        "no production",
        "no ",
        "not ",
        "lack",
        "limited",
        "partial",
        "not yet",
        "unproven",
    )
    return any(marker in lower for marker in markers)


def _capability_tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", _norm(text))
        if len(token) > 2
    }


_EXPERIENCE_CUES = (
    "experience",
    "professional",
    "production",
    "hands-on",
    "worked",
    "used",
    "applied",
    "role",
    "employment",
    "project",
    "skills",
)


def _has_experience_cue(text: str) -> bool:
    return any(cue in text for cue in _EXPERIENCE_CUES)


def _explicit_absence_for_capability(claim: str, capability: str) -> bool:
    if not _claim_contains_capability(claim, capability):
        return False
    lower = claim.lower()
    segments = re.split(r"(?<=[.!?;])|\band\b|\bor\b", lower)
    return any(
        _claim_contains_capability(segment, capability)
        and _has_experience_cue(segment)
        and _explicit_lack_marker(segment)
        for segment in segments
    )


def _token_variants(token: str) -> set[str]:
    variants = {token, token + "s"}
    if token.endswith("s"):
        variants.add(token[:-1])
    return variants


def _claim_contains_capability(claim: str, capability: str) -> bool:
    normalized_capability = _norm(capability)
    if not normalized_capability:
        return False
    if normalized_capability in _norm(claim):
        return True
    claim_tokens = _capability_tokens(claim)
    capability_tokens = _capability_tokens(capability)
    if not capability_tokens:
        return False
    for token in capability_tokens:
        if not (_token_variants(token) & claim_tokens):
            return False
    return True


def _validate_suggested_wording(
    recommendation: RecommendationRecord,
    evidence_by_id: Mapping[str, EvidenceRecord],
) -> None:
    wording = recommendation.suggested_wording.strip()
    if not wording:
        return
    normalized_wording = _norm(wording)
    candidate_records = [
        evidence_by_id[evidence_id]
        for evidence_id in recommendation.evidence_ids
        if evidence_by_id[evidence_id].source_type in CANDIDATE_EVIDENCE_SOURCES
    ]
    matches = [
        record
        for record in candidate_records
        if normalized_wording in _norm(record.claim_or_capability)
    ]
    _require(
        bool(matches),
        "suggested_wording must be a verbatim quote from a single candidate evidence record",
    )


def _validate_claim(
    claim: ClaimRecord,
    recommendation: RecommendationRecord,
    evidence_by_id: Mapping[str, EvidenceRecord],
) -> None:
    _require(bool(claim.claim_id.strip()), "claim_id must be non-empty")
    _require(bool(claim.text.strip()), "claim text must be non-empty")
    _require(
        len(claim.evidence_ids) == 1,
        "each claim must reference exactly one evidence record",
    )
    evidence_id = claim.evidence_ids[0]
    _require(
        evidence_id in evidence_by_id,
        f"claim {claim.claim_id!r} references unknown evidence: {evidence_id!r}",
    )
    _require(
        evidence_id in recommendation.evidence_ids,
        f"claim {claim.claim_id!r} references evidence not listed in recommendation.evidence_ids",
    )
    normalized_claim = _norm(claim.text)
    _require(
        normalized_claim in _norm(evidence_by_id[evidence_id].claim_or_capability),
        f"claim {claim.claim_id!r} must be a verbatim quote from "
        f"{evidence_id!r}",
    )


def _validate_recommendation(
    recommendation: RecommendationRecord,
    evidence_by_id: Mapping[str, EvidenceRecord],
    allowed_targets: Sequence[str],
    conflict_ids: set[str],
) -> None:
    _require(recommendation.category in CATEGORIES, f"invalid category: {recommendation.category!r}")
    _require(recommendation.priority in PRIORITIES, f"invalid priority: {recommendation.priority!r}")
    _require(recommendation.confidence in CONFIDENCE_VALUES, f"invalid confidence: {recommendation.confidence!r}")
    _require(
        recommendation.established_vs_inference in ESTABLISHED_VS_INFERENCE,
        f"invalid established_vs_inference: {recommendation.established_vs_inference!r}",
    )
    _require(
        bool(recommendation.relevant_section.strip()),
        "relevant_section must be non-empty",
    )
    _require(
        recommendation.issue_or_opportunity in ISSUE_TYPES,
        "issue_or_opportunity must be a controlled issue type, not prose",
    )
    _require(
        recommendation.rationale in RATIONALE_CODES,
        "rationale must be a controlled rationale code, not prose",
    )
    _require(
        bool(recommendation.claims),
        "every recommendation must include at least one factual claim",
    )
    _require(
        isinstance(recommendation.candidate_confirmation_required, bool),
        "candidate_confirmation_required must be boolean",
    )

    _require(
        bool(recommendation.evidence_ids),
        "every recommendation must reference at least one evidence ID",
    )
    _require(
        len(set(recommendation.evidence_ids)) == len(recommendation.evidence_ids),
        "evidence_ids contains duplicates",
    )
    missing_evidence = [
        evidence_id
        for evidence_id in recommendation.evidence_ids
        if evidence_id not in evidence_by_id
    ]
    _require(
        not missing_evidence,
        "unknown evidence IDs: " + ", ".join(missing_evidence),
    )
    for claim in recommendation.claims:
        _validate_claim(claim, recommendation, evidence_by_id)

    _require(
        len(set(recommendation.requirement_evidence_ids)) == len(recommendation.requirement_evidence_ids),
        "requirement_evidence_ids contains duplicates",
    )
    missing_requirements = [
        evidence_id
        for evidence_id in recommendation.requirement_evidence_ids
        if evidence_id not in evidence_by_id
    ]
    _require(
        not missing_requirements,
        "unknown requirement evidence IDs: " + ", ".join(missing_requirements),
    )
    for evidence_id in recommendation.requirement_evidence_ids:
        _require(
            evidence_by_id[evidence_id].source_type in MARKET_EVIDENCE_SOURCES,
            f"requirement evidence {evidence_id!r} is not a job/market source",
        )

    _require(
        bool(recommendation.target_roles_or_specialisations),
        "target_roles_or_specialisations must not be empty",
    )
    allowed = {_norm(target) for target in allowed_targets}
    _require(bool(allowed), "at least one allowed target role/specialisation is required")
    invalid_targets = [
        target
        for target in recommendation.target_roles_or_specialisations
        if _norm(target) not in allowed
    ]
    _require(
        not invalid_targets,
        "recommendation targets unrelated field(s): " + ", ".join(invalid_targets),
    )

    referenced = [evidence_by_id[evidence_id] for evidence_id in recommendation.evidence_ids]
    candidate_evidence = [
        record for record in referenced if record.source_type in CANDIDATE_EVIDENCE_SOURCES
    ]
    market_evidence = [
        record for record in referenced if record.source_type in MARKET_EVIDENCE_SOURCES
    ]

    if any(
        record.candidate_confirmation_required
        or record.classification in {"AWAITING_CONFIRMATION", "INFERRED", "UNKNOWN"}
        or record.confidence == "Low"
        or (record.source_type in CANDIDATE_EVIDENCE_SOURCES and bool(record.uncertainty))
        for record in referenced
    ):
        _require(
            recommendation.candidate_confirmation_required,
            "candidate confirmation is required for inferred/unverified/low-confidence evidence",
        )
        _require(
            bool(recommendation.candidate_confirmation_question.strip()),
            "candidate_confirmation_question is required when candidate confirmation is required",
        )

    conflicting_ids = {
        evidence_id
        for evidence_id in recommendation.evidence_ids + recommendation.requirement_evidence_ids
        if evidence_id in conflict_ids
    }
    if conflicting_ids:
        _require(
            bool(recommendation.uncertainty.strip()),
            "conflicting sources must be surfaced with uncertainty",
        )
        _require(
            recommendation.candidate_confirmation_required,
            "conflicting sources require candidate confirmation",
        )
        _require(
            bool(recommendation.candidate_confirmation_question.strip()),
            "conflicting sources require a candidate-confirmation question",
        )

    if recommendation.established_vs_inference != "ESTABLISHED":
        _require(
            recommendation.candidate_confirmation_required,
            "candidate confirmation is required for inferred/mixed recommendations",
        )
        _require(
            bool(recommendation.candidate_confirmation_question.strip()),
            "candidate_confirmation_question is required for inferred/mixed recommendations",
        )

    if recommendation.category == "UNDERREPRESENTED_EXPERIENCE":
        _require(
            any(record.source_type in CANDIDATE_EVIDENCE_SOURCES for record in candidate_evidence),
            "underrepresented-experience recommendations require resume/profile evidence",
        )
    elif recommendation.category == "UNVERIFIED_MISSING_EVIDENCE":
        _require(
            not recommendation.suggested_wording.strip(),
            "unverified/missing-evidence recommendations must not propose resume wording",
        )
        _require(
            recommendation.established_vs_inference != "ESTABLISHED",
            "unverified/missing-evidence recommendations must not be ESTABLISHED",
        )
        _require(
            recommendation.candidate_confirmation_required,
            "unverified/missing-evidence recommendations require candidate confirmation",
        )
        _require(
            bool(recommendation.candidate_confirmation_question.strip()),
            "unverified/missing-evidence recommendations require a candidate-confirmation question",
        )
    elif recommendation.category == "TRANSFERABLE_STRENGTHS":
        _require(
            any(record.source_type in CANDIDATE_EVIDENCE_SOURCES for record in candidate_evidence),
            "transferable-strength recommendations require resume/profile evidence",
        )
        _require(
            any(
                record.experience_context in {"EMPLOYMENT", "PROJECT", "TRANSFERABLE"}
                for record in candidate_evidence
            ),
            "transferable-strength recommendations require employment/project/transferable evidence",
        )
    elif recommendation.category == "DEVELOPMENT_GAP":
        _require(
            bool(recommendation.requirement_evidence_ids),
            "development-gap recommendations require requirement evidence",
        )
        _require(
            bool(recommendation.gap_capability.strip()),
            "development-gap recommendations require gap_capability",
        )
        _require(
            any(record.source_type in MARKET_EVIDENCE_SOURCES for record in market_evidence),
            "development-gap recommendations require job/market evidence",
        )
        _require(
            any(record.source_type in CANDIDATE_EVIDENCE_SOURCES for record in candidate_evidence),
            "development-gap recommendations require candidate/resume/profile evidence",
        )
        capability_absence_evidence = [
            record
            for record in candidate_evidence
            if _explicit_absence_for_capability(
                record.claim_or_capability,
                recommendation.gap_capability,
            )
        ]
        _require(
            bool(capability_absence_evidence),
            "development-gap recommendations require capability-specific absence "
            "evidence; unrelated statements or missing documentation are not proof "
            f"of absence for {recommendation.gap_capability!r}",
        )
        capability_market_evidence = [
            record
            for record in market_evidence
            if _claim_contains_capability(
                record.claim_or_capability,
                recommendation.gap_capability,
            )
        ]
        _require(
            bool(capability_market_evidence),
            "development-gap recommendations require requirement evidence naming "
            f"{recommendation.gap_capability!r}",
        )
        _require(
            any(
                claim.evidence_ids[0] in {record.evidence_id for record in capability_absence_evidence}
                and _claim_contains_capability(claim.text, recommendation.gap_capability)
                for claim in recommendation.claims
            ),
            "development-gap claims must include the capability-specific absence evidence",
        )
        _require(
            any(
                claim.evidence_ids[0] in {record.evidence_id for record in capability_market_evidence}
                and _claim_contains_capability(claim.text, recommendation.gap_capability)
                for claim in recommendation.claims
            ),
            "development-gap claims must include the requirement evidence for the "
            "capability",
        )
        _require(
            not recommendation.suggested_wording.strip(),
            "development-gap recommendations must not propose resume wording",
        )
        _require(
            recommendation.priority == "DEVELOPMENT_OPPORTUNITY",
            "development-gap recommendations require DEVELOPMENT_OPPORTUNITY priority",
        )
        _require(
            recommendation.established_vs_inference in {"INFERRED", "MIXED"},
            "development-gap recommendations must not be ESTABLISHED",
        )
        _require(
            recommendation.candidate_confirmation_required,
            "development-gap recommendations require candidate confirmation",
        )
        _require(
            bool(recommendation.candidate_confirmation_question.strip()),
            "development-gap recommendations require a candidate-confirmation question",
        )

    if recommendation.ats_market_relevance.strip():
        _require(
            bool(recommendation.requirement_evidence_ids),
            "ATS/market relevance requires requirement evidence",
        )
        requirement_text = " ".join(
            evidence_by_id[evidence_id].claim_or_capability
            for evidence_id in recommendation.requirement_evidence_ids
        )
        normalized_requirements = _norm(requirement_text)
        keywords = [
            keyword.strip()
            for keyword in re.split(r"[;,]", recommendation.ats_market_relevance)
            if keyword.strip()
        ]
        _require(bool(keywords), "ats_market_relevance must contain keywords")
        for keyword in keywords:
            _require(
                _norm(keyword) in normalized_requirements,
                f"ATS/market keyword not supported by requirement evidence: {keyword!r}",
            )

    if recommendation.suggested_wording.strip():
        _validate_suggested_wording(recommendation, evidence_by_id)


def _validate_ats_claim(
    claim: ClaimRecord,
    finding: AtsFinding,
    evidence_by_id: Mapping[str, EvidenceRecord],
) -> None:
    _require(bool(claim.claim_id.strip()), "ATS claim_id must be non-empty")
    _require(bool(claim.text.strip()), "ATS claim text must be non-empty")
    _require(
        len(claim.evidence_ids) == 1,
        "each ATS claim must reference exactly one evidence record",
    )
    evidence_id = claim.evidence_ids[0]
    _require(
        evidence_id in evidence_by_id,
        f"ATS claim {claim.claim_id!r} references unknown evidence: {evidence_id!r}",
    )
    _require(
        evidence_id in finding.resume_evidence_ids
        or evidence_id in finding.requirement_evidence_ids,
        f"ATS claim {claim.claim_id!r} references evidence not listed on the finding",
    )
    _require(
        _norm(claim.text) in _norm(evidence_by_id[evidence_id].claim_or_capability),
        f"ATS claim {claim.claim_id!r} must be a verbatim quote from {evidence_id!r}",
    )


def _expected_candidate_support(
    finding: AtsFinding,
    evidence_by_id: Mapping[str, EvidenceRecord],
) -> str:
    if finding.dimension in {"STRUCTURE", "FORMATTING_PARSING"}:
        return "NOT_APPLICABLE"
    candidate_ids = [
        evidence_id
        for evidence_id in finding.resume_evidence_ids
        if evidence_by_id[evidence_id].source_type in CANDIDATE_EVIDENCE_SOURCES
    ]
    if not candidate_ids:
        return "EVIDENCE_INSUFFICIENT"
    records = [evidence_by_id[evidence_id] for evidence_id in candidate_ids]
    if any(
        record.classification == "AWAITING_CONFIRMATION"
        or record.candidate_confirmation_required
        for record in records
    ):
        return "AWAITING_CONFIRMATION"
    contexts = {record.experience_context for record in records}
    if contexts == {"TRAINING"}:
        return "SUPPORTED_TRAINING_ONLY"
    if contexts == {"PROJECT"}:
        return "SUPPORTED_PROJECT_ONLY"
    if contexts == {"EMPLOYMENT"}:
        return "SUPPORTED_DIRECT_EMPLOYMENT"
    return "PARTIAL_CONTEXT_LIMIT"


def _validate_ats_finding(
    finding: AtsFinding,
    evidence_by_id: Mapping[str, EvidenceRecord],
    recommendation_ids: set[str],
) -> None:
    _require(bool(finding.finding_id.strip()), "ATS finding_id must be non-empty")
    _require(finding.dimension in ATS_DIMENSIONS, f"invalid ATS dimension: {finding.dimension!r}")
    _require(
        finding.finding_type in ATS_FINDING_TYPES[finding.dimension],
        f"invalid ATS finding_type for {finding.dimension}: {finding.finding_type!r}",
    )
    _require(
        finding.candidate_support in CANDIDATE_SUPPORT_VALUES,
        f"invalid candidate_support: {finding.candidate_support!r}",
    )
    _require(finding.confidence in CONFIDENCE_VALUES, f"invalid ATS confidence: {finding.confidence!r}")
    _require(
        finding.established_vs_inference in ESTABLISHED_VS_INFERENCE,
        f"invalid established_vs_inference: {finding.established_vs_inference!r}",
    )

    for label, ids in (
        ("requirement_evidence_ids", finding.requirement_evidence_ids),
        ("resume_evidence_ids", finding.resume_evidence_ids),
    ):
        _require(
            len(set(ids)) == len(ids),
            f"ATS finding {finding.finding_id!r} {label} contains duplicates",
        )
        missing = [evidence_id for evidence_id in ids if evidence_id not in evidence_by_id]
        _require(
            not missing,
            f"ATS finding {finding.finding_id!r} has unknown {label}: {', '.join(missing)}",
        )
    for evidence_id in finding.requirement_evidence_ids:
        _require(
            evidence_by_id[evidence_id].source_type in MARKET_EVIDENCE_SOURCES,
            f"ATS finding {finding.finding_id!r} requirement evidence {evidence_id!r} is not job/market",
        )
    for evidence_id in finding.resume_evidence_ids:
        _require(
            evidence_by_id[evidence_id].source_type in CANDIDATE_EVIDENCE_SOURCES,
            f"ATS finding {finding.finding_id!r} resume evidence {evidence_id!r} is not candidate",
        )
    for recommendation_id in finding.related_recommendation_ids:
        _require(
            recommendation_id in recommendation_ids,
            f"ATS finding {finding.finding_id!r} references unknown recommendation: {recommendation_id!r}",
        )

    if finding.finding_type == "NOT_ASSESSABLE":
        _require(
            not finding.claims,
            f"ATS finding {finding.finding_id!r} must not include factual claims",
        )
        _require(
            not finding.requirement_evidence_ids and not finding.resume_evidence_ids,
            f"ATS finding {finding.finding_id!r} must not cite evidence when not assessable",
        )
        _require(
            not finding.candidate_confirmation_required
            and not finding.candidate_confirmation_question.strip(),
            f"ATS finding {finding.finding_id!r} must not require candidate confirmation when not assessable",
        )
    else:
        for claim in finding.claims:
            _validate_ats_claim(claim, finding, evidence_by_id)
            _require(
                claim.evidence_ids[0] in finding.resume_evidence_ids,
                f"ATS finding {finding.finding_id!r} claim must cite candidate "
                "resume evidence, not job/market evidence",
            )
        if finding.finding_type not in {
            "EVIDENCE_INSUFFICIENT",
            "AWAITING_CONFIRMATION",
        } and not (
            finding.dimension == "FORMATTING_PARSING"
            and finding.finding_type in {"ASSESSED", "PARTIAL"}
        ):
            _require(
                bool(finding.claims),
                f"ATS finding {finding.finding_id!r} must include at least one claim",
            )

    if finding.dimension != "KEYWORD_TERMINOLOGY":
        _require(
            not finding.term_or_phrase.strip(),
            f"ATS finding {finding.finding_id!r} may set term_or_phrase only for keyword terminology",
        )
    else:
        _require(
            bool(finding.term_or_phrase.strip()),
            f"ATS keyword finding {finding.finding_id!r} requires term_or_phrase",
        )
        _require(
            bool(finding.requirement_evidence_ids),
            f"ATS keyword finding {finding.finding_id!r} requires requirement evidence",
        )
        normalized_term = _norm(finding.term_or_phrase)
        _require(
            any(
                normalized_term in _norm(evidence_by_id[evidence_id].claim_or_capability)
                for evidence_id in finding.requirement_evidence_ids
            ),
            f"ATS keyword finding {finding.finding_id!r} term is not in requirement evidence",
        )

    if finding.dimension != "STRUCTURE":
        _require(
            not finding.section.strip(),
            f"ATS finding {finding.finding_id!r} may set section only for structure",
        )
    else:
        if finding.finding_type == "NOT_ASSESSABLE":
            _require(
                not finding.section.strip(),
                f"ATS structure finding {finding.finding_id!r} must not set section when not assessable",
            )
        else:
            _require(
                bool(finding.section.strip()),
                f"ATS structure finding {finding.finding_id!r} requires section",
            )
            normalized_section = _norm(finding.section)
            _require(
                any(
                    record.is_heading
                    and _norm(record.claim_or_capability) == normalized_section
                    and record.evidence_id in finding.resume_evidence_ids
                    for record in evidence_by_id.values()
                ),
                f"ATS structure finding {finding.finding_id!r} section is not an observed heading in resume evidence",
            )

    expected_support = _expected_candidate_support(finding, evidence_by_id)
    _require(
        finding.candidate_support == expected_support,
        f"ATS finding {finding.finding_id!r} candidate_support must be {expected_support!r}",
    )

    if finding.dimension == "KEYWORD_TERMINOLOGY":
        if finding.finding_type == "ALIGNED":
            _require(
                bool(finding.resume_evidence_ids),
                f"ATS keyword finding {finding.finding_id!r} requires candidate evidence",
            )
            _require(
                finding.established_vs_inference == "ESTABLISHED",
                f"ATS keyword finding {finding.finding_id!r} must be established when aligned",
            )
            _require(
                not finding.candidate_confirmation_required,
                f"ATS keyword finding {finding.finding_id!r} must not require confirmation when aligned",
            )
            normalized_term = _norm(finding.term_or_phrase)
            _require(
                any(
                    normalized_term in _norm(evidence_by_id[evidence_id].claim_or_capability)
                    for evidence_id in finding.resume_evidence_ids
                    if evidence_by_id[evidence_id].source_type in CANDIDATE_EVIDENCE_SOURCES
                ),
                f"ATS keyword finding {finding.finding_id!r} candidate evidence does not contain the term",
            )
            _require(
                any(
                    normalized_term in _norm(claim.text)
                    for claim in finding.claims
                ),
                f"ATS keyword finding {finding.finding_id!r} a claim must contain the term",
            )
        elif finding.finding_type == "TERMINOLOGY_GAP":
            _require(
                bool(finding.resume_evidence_ids),
                f"ATS keyword finding {finding.finding_id!r} requires candidate capability evidence",
            )
            normalized_term = _norm(finding.term_or_phrase)
            _require(
                not any(
                    normalized_term in _norm(evidence_by_id[evidence_id].claim_or_capability)
                    for evidence_id in finding.resume_evidence_ids
                    if evidence_by_id[evidence_id].source_type in CANDIDATE_EVIDENCE_SOURCES
                ),
                f"ATS keyword finding {finding.finding_id!r} must not be a terminology gap when candidate evidence contains the term",
            )
            _require(
                not any(
                    normalized_term in _norm(claim.text)
                    for claim in finding.claims
                ),
                f"ATS keyword finding {finding.finding_id!r} claims must not contain the missing term",
            )
            _require(
                finding.candidate_confirmation_required,
                f"ATS keyword finding {finding.finding_id!r} requires candidate confirmation for a terminology gap",
            )
            _require(
                finding.established_vs_inference in {"INFERRED", "MIXED"},
                f"ATS keyword finding {finding.finding_id!r} must be inferred or mixed for a terminology gap",
            )
            _require(
                bool(finding.candidate_confirmation_question.strip()),
                f"ATS keyword finding {finding.finding_id!r} requires a candidate-confirmation question",
            )
        elif finding.finding_type == "PARTIAL_CONTEXT_LIMIT":
            _require(
                bool(finding.resume_evidence_ids),
                f"ATS keyword finding {finding.finding_id!r} requires candidate evidence",
            )
            if finding.established_vs_inference != "ESTABLISHED":
                _require(
                    finding.candidate_confirmation_required,
                    f"ATS keyword finding {finding.finding_id!r} requires candidate confirmation",
                )
                _require(
                    bool(finding.candidate_confirmation_question.strip()),
                    f"ATS keyword finding {finding.finding_id!r} requires a candidate-confirmation question",
                )
        if finding.finding_type == "EVIDENCE_INSUFFICIENT":
            _require(
                not finding.resume_evidence_ids,
                f"ATS keyword finding {finding.finding_id!r} must not cite candidate evidence when insufficient",
            )
            _require(
                not finding.claims,
                f"ATS keyword finding {finding.finding_id!r} must not include claims when evidence is insufficient",
            )
        if finding.finding_type == "AWAITING_CONFIRMATION":
            _require(
                finding.candidate_support == "AWAITING_CONFIRMATION",
                f"ATS keyword finding {finding.finding_id!r} requires awaiting-confirmation candidate support",
            )

    if finding.dimension == "RESPONSIBILITIES_ACHIEVEMENTS":
        _require(
            bool(finding.resume_evidence_ids),
            f"ATS responsibilities finding {finding.finding_id!r} requires resume evidence",
        )

    if finding.dimension == "FORMATTING_PARSING":
        _require(
            finding.finding_type in {"NOT_ASSESSABLE", "ASSESSED", "PARTIAL"},
            f"ATS formatting finding {finding.finding_id!r} has an invalid type",
        )
        _require(
            finding.candidate_support == "NOT_APPLICABLE",
            f"ATS formatting finding {finding.finding_id!r} must use NOT_APPLICABLE candidate support",
        )
        _require(
            not finding.claims
            and not finding.requirement_evidence_ids
            and not finding.resume_evidence_ids
            and not finding.related_recommendation_ids,
            f"ATS formatting finding {finding.finding_id!r} must not cite evidence or link recommendations",
        )
        if finding.finding_type in {"ASSESSED", "PARTIAL"}:
            uncertainty = finding.uncertainty.lower()
            _require(
                "document inspection" in uncertainty
                and "no ats parser" in uncertainty,
                f"ATS formatting finding {finding.finding_id!r} must distinguish document inspection from parser testing",
            )
    elif not (
        finding.dimension == "FORMATTING_PARSING"
        and finding.finding_type == "NOT_ASSESSABLE"
        and finding.established_vs_inference == "ESTABLISHED"
    ):
        if finding.established_vs_inference != "ESTABLISHED":
            _require(
                finding.candidate_confirmation_required,
                f"ATS finding {finding.finding_id!r} requires candidate confirmation when inferred",
            )
            _require(
                bool(finding.candidate_confirmation_question.strip()),
                f"ATS finding {finding.finding_id!r} requires a candidate-confirmation question when inferred",
            )
    if finding.finding_type in {
        "EVIDENCE_INSUFFICIENT",
        "AWAITING_CONFIRMATION",
        "OUTCOME_EVIDENCE_INSUFFICIENT",
        "NEEDS_CONFIRMATION",
    }:
        _require(
            finding.candidate_confirmation_required,
            f"ATS finding {finding.finding_id!r} requires candidate confirmation",
        )
        _require(
            bool(finding.candidate_confirmation_question.strip()),
            f"ATS finding {finding.finding_id!r} requires a candidate-confirmation question",
        )


def _validate_ats_assessment(
    assessment: AtsAssessment,
    evidence_by_id: Mapping[str, EvidenceRecord],
    allowed_targets: Sequence[str],
    recommendation_ids: set[str],
) -> None:
    _require(assessment.schema_version == ATS_SCHEMA_VERSION, "ats.schema_version is invalid")
    _require(
        assessment.input_format in ATS_INPUT_FORMAT_VALUES,
        "ats.input_format is invalid",
    )
    _require(not assessment.parser_tested, "ATS parser testing is out of scope and must be false")
    if assessment.input_format == "PLAIN_TEXT":
        _require(
            assessment.document_inspection is None
            or assessment.document_inspection.get("inspected") is not True,
            "plain-text ATS assessment must not claim document inspection",
        )
        _require(
            any(
                finding.dimension == "FORMATTING_PARSING"
                and finding.finding_type == "NOT_ASSESSABLE"
                for finding in assessment.findings
            ),
            "plain-text ATS assessment must include a FORMATTING_PARSING NOT_ASSESSABLE finding",
        )
    else:
        inspection = assessment.document_inspection
        _require(
            isinstance(inspection, Mapping),
            "DOCX/PDF ATS assessment must include document_inspection",
        )
        assert isinstance(inspection, Mapping)
        _require(
            inspection.get("inspected") is True,
            "DOCX/PDF ATS assessment document_inspection must mark inspected true",
        )
        _require(
            inspection.get("parser_tested") is False,
            "DOCX/PDF ATS assessment document_inspection must set parser_tested false",
        )
        _require(
            inspection.get("input_format") == assessment.input_format,
            "document_inspection.input_format must match ats.input_format",
        )
        _require(
            any(
                finding.dimension == "FORMATTING_PARSING"
                and finding.finding_type in {"ASSESSED", "PARTIAL"}
                for finding in assessment.findings
            ),
            "DOCX/PDF ATS assessment must include an ASSESSED or PARTIAL FORMATTING_PARSING finding",
        )
    _require(bool(assessment.target_roles_or_specialisations), "ATS target roles must not be empty")
    allowed = {_norm(target) for target in allowed_targets}
    _require(bool(allowed), "at least one allowed ATS target role is required")
    invalid_targets = [
        target
        for target in assessment.target_roles_or_specialisations
        if _norm(target) not in allowed
    ]
    _require(
        not invalid_targets,
        "ATS targets unrelated field(s): " + ", ".join(invalid_targets),
    )
    _require(
        len(set(assessment.requirement_evidence_ids)) == len(assessment.requirement_evidence_ids),
        "ATS requirement_evidence_ids contains duplicates",
    )
    missing_requirements = [
        evidence_id
        for evidence_id in assessment.requirement_evidence_ids
        if evidence_id not in evidence_by_id
    ]
    _require(
        not missing_requirements,
        "ATS has unknown requirement evidence IDs: " + ", ".join(missing_requirements),
    )
    for evidence_id in assessment.requirement_evidence_ids:
        _require(
            evidence_by_id[evidence_id].source_type in MARKET_EVIDENCE_SOURCES,
            f"ATS requirement evidence {evidence_id!r} is not job/market",
        )
    _require(bool(assessment.findings), "ATS assessment must include at least one finding")
    seen_findings: set[str] = set()
    for finding in assessment.findings:
        _require(
            finding.finding_id not in seen_findings,
            f"duplicate ATS finding_id: {finding.finding_id!r}",
        )
        seen_findings.add(finding.finding_id)
        _validate_ats_finding(
            finding,
            evidence_by_id,
            recommendation_ids,
        )


def _validate_analysis(
    result: AnalysisResult,
    allowed_targets: Sequence[str],
) -> None:
    seen_evidence: set[str] = set()
    for record in result.evidence:
        _validate_evidence_record(record)
        _require(
            record.evidence_id not in seen_evidence,
            f"duplicate evidence_id: {record.evidence_id}",
        )
        seen_evidence.add(record.evidence_id)

    evidence_by_id = {record.evidence_id: record for record in result.evidence}
    conflicts = _find_numeric_conflicts(result.evidence)
    conflict_ids = {
        evidence_id
        for ids, _ in conflicts
        for evidence_id in ids
    }
    seen_recommendations: set[str] = set()
    for recommendation in result.recommendations:
        _require(
            recommendation.recommendation_id not in seen_recommendations,
            f"duplicate recommendation_id: {recommendation.recommendation_id}",
        )
        seen_recommendations.add(recommendation.recommendation_id)
        _validate_recommendation(
            recommendation,
            evidence_by_id,
            allowed_targets,
            conflict_ids,
        )

    if result.ats_assessment is None:
        raise AnalysisValidationError("ATS assessment is required")
    _validate_ats_assessment(
        result.ats_assessment,
        evidence_by_id,
        allowed_targets,
        seen_recommendations,
    )


def build_resume_request(
    *,
    candidate: Mapping[str, Any],
    resume_text: str,
    opportunities: Sequence[Mapping[str, Any]] = (),
    target_roles: Sequence[str] | None = None,
    adjacent_specialisations: Sequence[str] | None = None,
    input_format: str = "PLAIN_TEXT",
    document_structure: Mapping[str, Any] | None = None,
    level: str = LEVEL,
) -> dict[str, Any]:
    """Build the deterministic Hermes prompt and evidence contract.

    This performs no model execution. The returned prompt is the complete
    application-facing contract; evidence is included so the submit step can
    validate a Hermes-generated result without recomputing the evidence set.
    """

    if not isinstance(candidate, Mapping):
        raise ResumeCoreError("candidate must be a mapping")
    if not isinstance(resume_text, str):
        raise ResumeCoreError("resume_text must be a string")
    if input_format not in {"PLAIN_TEXT", "DOCX", "PDF"}:
        raise ResumeCoreError("input_format must be PLAIN_TEXT, DOCX or PDF")
    if level not in {LEVEL, LEVEL_2}:
        raise ResumeCoreError(f"unsupported analysis level: {level!r}")

    data = _candidate_data(candidate)
    resume_value = data.get("resume")
    resume_reference = (
        str(resume_value.get("file_id") or "resume.txt")
        if isinstance(resume_value, Mapping)
        else "resume.txt"
    )
    candidate_id = str(
        data.get("id")
        or data.get("candidate_id")
        or data.get("name")
        or "synthetic-candidate"
    )
    evidence = build_evidence(candidate, resume_text, opportunities)
    allowed_targets = _allowed_targets(
        candidate,
        target_roles,
        adjacent_specialisations,
    )
    prompt = _build_prompt(
        evidence,
        allowed_targets,
        input_format=input_format,
        document_structure=document_structure,
        level=level,
    )
    return {
        "schema_version": "resume.request.v1",
        "level": level,
        "candidate_id": candidate_id,
        "resume_reference": resume_reference,
        "input_format": input_format,
        "evidence": [asdict(record) for record in evidence],
        "allowed_targets": list(allowed_targets),
        "prompt": prompt,
    }


def submit_resume_result(
    request: Mapping[str, Any],
    completion: Mapping[str, Any],
) -> AnalysisResult:
    """Validate a Hermes-generated Resume Intelligence result against a request."""

    if not isinstance(request, Mapping):
        raise ResumeCoreError("resume request must be a mapping")
    if not isinstance(completion, Mapping):
        raise ResumeCoreError("Hermes completion must be a mapping")
    required = {
        "schema_version",
        "level",
        "candidate_id",
        "resume_reference",
        "input_format",
        "evidence",
        "allowed_targets",
        "prompt",
    }
    missing = sorted(required - set(request))
    if missing:
        raise ResumeCoreError(
            "resume request is missing keys: " + ", ".join(missing)
        )
    if request["schema_version"] != "resume.request.v1":
        raise ResumeCoreError("unsupported resume request schema_version")
    if not isinstance(request["evidence"], list):
        raise ResumeCoreError("resume request evidence must be an array")
    if not isinstance(request["allowed_targets"], list):
        raise ResumeCoreError("resume request allowed_targets must be an array")

    payload = _parse_completion(completion)
    recommendations = _parse_recommendations(payload)
    ats = _parse_ats(payload["ats"])
    if ats.input_format != request["input_format"]:
        raise AnalysisValidationError(
            "ats.input_format must match the requested resume input format"
        )
    evidence = [EvidenceRecord(**item) for item in request["evidence"]]
    warnings = [message for _, message in _find_numeric_conflicts(evidence)]
    result = AnalysisResult(
        schema_version=SCHEMA_VERSION,
        level=str(request["level"]),
        candidate_id=str(request["candidate_id"]),
        resume_reference=str(request["resume_reference"]),
        evidence=evidence,
        recommendations=recommendations,
        warnings=warnings,
        ats_assessment=ats,
    )
    _validate_analysis(result, request["allowed_targets"])
    return result


def run_analysis(
    *,
    candidate: Mapping[str, Any],
    resume_text: str,
    opportunities: Sequence[Mapping[str, Any]] = (),
    target_roles: Sequence[str] | None = None,
    adjacent_specialisations: Sequence[str] | None = None,
    model: CompletionSource | None = None,
    input_format: str = "PLAIN_TEXT",
    document_structure: Mapping[str, Any] | None = None,
    level: str = LEVEL,
) -> AnalysisResult:
    """Run isolated Resume Intelligence analysis with explicit inputs.

    ``level`` may be ``Level 1`` or ``Level 2``. Level 2 callers pass
    market-requirement evidence built from a validated research brief; this
    function itself does not fetch or generate research. Tests must inject an
    offline completion source; this function never calls the normal pipeline or
    external research adapters.
    """

    if not isinstance(candidate, Mapping):
        raise ResumeCoreError("candidate must be a mapping")
    if not isinstance(resume_text, str):
        raise ResumeCoreError("resume_text must be a string")
    if input_format not in {"PLAIN_TEXT", "DOCX", "PDF"}:
        raise ResumeCoreError("input_format must be PLAIN_TEXT, DOCX or PDF")
    if level not in {LEVEL, LEVEL_2}:
        raise ResumeCoreError(f"unsupported analysis level: {level!r}")
    if model is None:
        raise ResumeCoreError(
            "a Hermes-supplied completion source is required; "
            "JobQuest must not default to an internal proxy or model"
        )

    data = _candidate_data(candidate)
    resume_reference = str(
        (data.get("resume") or {}).get("file_id") or "resume.txt"
    ) if isinstance(data.get("resume"), Mapping) else "resume.txt"
    candidate_id = str(
        data.get("id")
        or data.get("candidate_id")
        or data.get("name")
        or "synthetic-candidate"
    )

    evidence = build_evidence(candidate, resume_text, opportunities)
    allowed_targets = _allowed_targets(candidate, target_roles, adjacent_specialisations)
    conflicts = _find_numeric_conflicts(evidence)
    warnings = [message for _, message in conflicts]

    prompt = _build_prompt(
        evidence,
        allowed_targets,
        input_format=input_format,
        document_structure=document_structure,
        level=level,
    )
    completion = model.complete(
        prompt,
        stage=(
            "RESUME_INTELLIGENCE_LEVEL_2"
            if level == LEVEL_2
            else "RESUME_INTELLIGENCE_LEVEL_1"
        ),
        purpose="analysis",
    )
    payload = _parse_completion(completion)
    recommendations = _parse_recommendations(payload)
    ats_assessment = _parse_ats(payload["ats"])
    if ats_assessment.input_format != input_format:
        raise AnalysisValidationError(
            "ats.input_format must match the requested resume input format"
        )
    result = AnalysisResult(
        schema_version=SCHEMA_VERSION,
        level=level,
        candidate_id=candidate_id,
        resume_reference=resume_reference,
        evidence=evidence,
        recommendations=recommendations,
        warnings=warnings,
        ats_assessment=ats_assessment,
    )
    _validate_analysis(result, allowed_targets)
    return result


def render_summary(result: AnalysisResult) -> str:
    lines = [
        f"Resume Intelligence {result.level} analysis (read-only, isolated)",
        f"Candidate: {result.candidate_id}",
        f"Resume: {result.resume_reference}",
        f"Evidence records: {len(result.evidence)}",
        f"Recommendations: {len(result.recommendations)}",
    ]
    if not result.recommendations:
        lines.append("No recommendations were justified by the supplied evidence.")
    else:
        for recommendation in result.recommendations:
            lines.append("")
            lines.append(
                f"[{recommendation.recommendation_id}] {recommendation.category} — "
                f"{recommendation.priority} — {recommendation.relevant_section}"
            )
            lines.append(
                f"Issue: {ISSUE_LABELS.get(recommendation.issue_or_opportunity, recommendation.issue_or_opportunity)}"
            )
            if recommendation.suggested_wording.strip():
                lines.append(f"Suggested wording: {recommendation.suggested_wording}")
            lines.append("Claims:")
            for claim in recommendation.claims:
                lines.append(
                    f"- {claim.claim_id} ({claim.evidence_ids[0]}): {claim.text}"
                )
            lines.append(
                f"Rationale: {RATIONALE_LABELS.get(recommendation.rationale, recommendation.rationale)}"
            )
            lines.append(
                f"Confidence: {recommendation.confidence}; "
                f"Established/inference: {recommendation.established_vs_inference}"
            )
            if recommendation.uncertainty.strip():
                lines.append(f"Uncertainty: {recommendation.uncertainty}")
            if recommendation.candidate_confirmation_required:
                lines.append(
                    "Candidate confirmation: "
                    f"{recommendation.candidate_confirmation_question or 'required'}"
                )
    if result.warnings:
        lines.extend(["", "Warnings:"])
        lines.extend(f"- {warning}" for warning in result.warnings)
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the isolated, read-only Level 1 Resume Intelligence analysis core "
            "on synthetic fixtures."
        )
    )
    parser.add_argument("--candidate", required=True, type=Path, help="candidate/profile YAML fixture")
    parser.add_argument("--resume", required=True, type=Path, help="plain-text resume fixture")
    parser.add_argument(
        "--opportunities",
        type=Path,
        help="optional JSON array of synthetic job descriptions/market requirements",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="optional output path; writes JSON there instead of stdout",
    )
    args = parser.parse_args(argv)

    try:
        candidate = yaml.safe_load(args.candidate.read_text(encoding="utf-8"))
        if not isinstance(candidate, Mapping):
            raise ResumeCoreError("candidate fixture must contain a YAML mapping")
        resume_text = args.resume.read_text(encoding="utf-8")
        opportunities: list[Mapping[str, Any]] = []
        if args.opportunities is not None:
            parsed_opportunities = json.loads(args.opportunities.read_text(encoding="utf-8"))
            if not isinstance(parsed_opportunities, list):
                raise ResumeCoreError("--opportunities must contain a JSON array")
            opportunities = parsed_opportunities

        result = run_analysis(
            candidate=candidate,
            resume_text=resume_text,
            opportunities=opportunities,
        )
        payload = {
            "analysis": result.to_dict(),
            "summary": render_summary(result),
        }
        output = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        if args.out is not None:
            args.out.write_text(output, encoding="utf-8")
        else:
            print(output, end="")
        return 0
    except (ResumeCoreError, AnalysisValidationError, OSError, yaml.YAMLError, json.JSONDecodeError) as exc:
        print(f"resume_intelligence_core: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())