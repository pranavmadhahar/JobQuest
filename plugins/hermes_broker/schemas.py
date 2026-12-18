"""Strict schemas for the JobQuest native Hermes integration."""

from __future__ import annotations

JOBQUEST_RUN = {
    "name": "jobquest_run",
    "description": (
        "Run one JobQuest evaluation over raw listings using the host-owned "
        "Hermes LLM interface. The tool performs no database, Sheets or Gmail "
        "operations of its own; it invokes the existing JobQuest pipeline and "
        "returns its structured result or an error envelope."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {
                "type": "string",
                "minLength": 1,
                "maxLength": 128,
                "description": "Stable durable run identifier.",
            },
            "raw_listings": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "minProperties": 1,
                },
                "description": "Normalized or adapter raw listings to evaluate.",
            },
            "l1_rules": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Optional inline L1 rules; omitted by default.",
            },
            "research": {
                "type": "object",
                "description": "Optional per-opportunity research evidence.",
            },
            "verification_attempts": {
                "type": "object",
                "description": "Optional per-opportunity URL verification attempts.",
            },
            "optional_verification_opportunities": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Opportunities allowed to omit verification.",
            },
            "default_research": {
                "type": "object",
                "description": "Evidence used when an opportunity has no per-opportunity research.",
            },
            "default_verification_attempts": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Verification attempts used when an opportunity has none.",
            },
        },
        "required": ["run_id", "raw_listings"],
        "additionalProperties": False,
    },
}

L2_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "outcome": {
            "type": "string",
            "enum": ["RETAIN", "EXCLUDE", "DEFER", "NOT_EVALUATED"],
        },
        "exclusion_rule_id": {"type": "string"},
        "exclusion_reason_codes": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "object"},
        "model": {"type": "string"},
        "prompt_version": {"type": "string"},
        "input_hash": {"type": "string"},
        "output_hash": {"type": "string"},
    },
    "required": ["outcome", "evidence"],
    "additionalProperties": False,
}

EVALUATION_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "technical_alignment": {
            "type": "string",
            "enum": ["Strong", "Moderate", "Weak", "Insufficient Evidence"],
        },
        "experience_eligibility": {
            "type": "string",
            "enum": ["Strong", "Moderate", "Weak", "Insufficient Evidence"],
        },
        "overall_suitability": {
            "type": "string",
            "enum": [
                "Strong Match",
                "Potential Match",
                "Weak Match",
                "Insufficient Evidence",
                "Not Suitable",
            ],
        },
        "recommendation": {
            "type": "string",
            "enum": ["Recommended", "Further Review", "Not Recommended", "Not Established"],
        },
        "confidence": {"type": "string", "enum": ["High", "Medium", "Low"]},
        "experience_flexibility": {
            "type": "string",
            "enum": ["Confirmed Flexible", "Potentially Flexible", "Not Established"],
        },
        "employer_attribution": {
            "type": "string",
            "enum": [
                "Direct employer",
                "Recruitment agency",
                "Job-board publisher",
                "End client",
                "Unknown",
            ],
        },
        "mandatory_barrier": {"type": "boolean"},
        "barrier_evidence": {"type": "object"},
        "barrier_confidence": {"type": "string"},
        "reason_codes": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "object"},
    },
    "required": [
        "technical_alignment",
        "experience_eligibility",
        "overall_suitability",
        "recommendation",
        "confidence",
        "experience_flexibility",
        "employer_attribution",
        "mandatory_barrier",
        "reason_codes",
        "evidence",
    ],
    "additionalProperties": False,
}
