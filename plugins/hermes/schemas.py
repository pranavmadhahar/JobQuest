"""Tool schemas exposed by the JobQuest Hermes plugin."""

JOBQUEST_SEARCH = {
    "name": "jobquest_search",
    "description": (
        "Start a new JobQuest discovery cycle using the candidate's "
        "local preferences.yaml configuration. Creates an initial search "
        "plan, executes eligible provider searches, and saves execution "
        "state for later resumption. New paid Apify Actor executions are "
        "disabled by default. Set allow_apify_execution=true only when "
        "the user has explicitly authorised starting new Apify runs."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "allow_apify_execution": {
                "type": "boolean",
                "description": (
                    "Allow new Naukri and Indeed Apify Actor executions. "
                    "Defaults to false. Enable only with explicit user "
                    "authorisation."
                ),
            },
        },
        "required": [],
    },
}


JOBQUEST_RESUME = {
    "name": "jobquest_resume",
    "description": (
        "Resume an existing JobQuest discovery cycle. Collects eligible "
        "previously started Apify runs and preserves the updated execution "
        "state. Does not create new search plans or start new Actor runs."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "allow_apify_collection": {
                "type": "boolean",
                "description": (
                    "Allow checking and collecting already-started Apify "
                    "runs. Defaults to true. Does not start new runs."
                ),
            },
        },
        "required": [],
    },
}


JOBQUEST_EXPAND = {
    "name": "jobquest_expand",
    "description": (
        "Expand an existing JobQuest discovery cycle. Uses saved execution "
        "state and observations to create an adaptive expansion plan, "
        "executes eligible searches, and saves the updated state. "
        "New paid Apify Actor executions are disabled by default."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "allow_apify_execution": {
                "type": "boolean",
                "description": (
                    "Allow new Naukri and Indeed Apify Actor executions. "
                    "Defaults to false. Enable only with explicit user "
                    "authorisation."
                ),
            },
        },
        "required": [],
    },
}


JOBQUEST_PREPARE_ASSESSMENT = {
    "name": "jobquest_prepare_assessment",
    "description": (
        "Prepare deterministic assessment context and output contracts for "
        "one or more opportunities. Hermes Agent must generate all reasoning, "
        "LLM execution, structured results and any correction. This tool "
        "persists discovery/L1 state and returns work items; it never calls "
        "a model."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "raw_listings": {"type": "array"},
            "candidate": {"type": "object"},
            "preferences": {"type": "object"},
            "manifest": {"type": "string"},
            "candidate_id": {"type": "string"},
            "policy_id": {"type": "string"},
            "l1_rules": {"type": "array"},
            "research": {"type": "object"},
            "verification_attempts": {"type": "object"},
            "optional_verification_opportunities": {"type": "array"},
        },
        "required": [
            "run_id",
            "raw_listings",
            "candidate",
            "preferences",
            "manifest",
        ],
    },
}


JOBQUEST_SUBMIT_ASSESSMENT = {
    "name": "jobquest_submit_assessment",
    "description": (
        "Validate and persist Hermes-generated assessments for one or more "
        "opportunities using per-opportunity idempotency and the one-correction "
        "bound. Invalid submissions return a structured correction request; "
        "this tool never generates the correction. It never calls a model."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "raw_listings": {"type": "array"},
            "candidate": {"type": "object"},
            "preferences": {"type": "object"},
            "manifest": {"type": "string"},
            "candidate_id": {"type": "string"},
            "policy_id": {"type": "string"},
            "l1_rules": {"type": "array"},
            "research": {"type": "object"},
            "verification_attempts": {"type": "object"},
            "optional_verification_opportunities": {"type": "array"},
            "submissions": {
                "type": "array",
                "description": (
                    "Per-opportunity objects with opportunity_id, l2, "
                    "preliminary, final and correction_attempt."
                ),
            },
        },
        "required": [
            "run_id",
            "raw_listings",
            "submissions",
            "candidate",
            "preferences",
            "manifest",
        ],
    },
}


JOBQUEST_ASSESSMENT_STATUS = {
    "name": "jobquest_assessment_status",
    "description": (
        "Read the durable work-item and canonical-assessment status for a "
        "prepared JobQuest scope. Returns raw/opportunity scope, required and "
        "remaining work, unresolved identities, and reconciliation status. "
        "This tool is read-only and cannot finalize or claim completion."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "scope_id": {"type": "string"},
        },
        "required": ["run_id"],
    },
}


JOBQUEST_PROTECT_HISTORICAL_ASSESSMENTS = {
    "name": "jobquest_protect_historical_assessments",
    "description": (
        "Explicitly protect valid terminal assessments created before the "
        "prepared run scope. Each protection must reference the exact current "
        "committed result ID and include a reason."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "assessments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "opportunity_id": {"type": "string"},
                        "assessment_id": {"type": "integer", "minimum": 1},
                        "reason": {"type": "string", "minLength": 1},
                    },
                    "required": ["opportunity_id", "assessment_id", "reason"],
                },
            },
        },
        "required": ["run_id", "assessments"],
    },
}


JOBQUEST_FINALIZE_ASSESSMENT = {
    "name": "jobquest_finalize_assessment",
    "description": (
        "Run the deterministic completion gate for a prepared assessment scope. "
        "Completion is rejected unless scope, committed terminal assessments, "
        "provenance, protections, and identity reconciliation all reconcile. "
        "This operation does not call a model or external provider."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "scope_id": {"type": "string"},
            "run_summary": {"type": "string"},
            "dimensions": {"type": "object"},
        },
        "required": ["run_id"],
    },
}


JOBQUEST_PREPARE_RESUME = {
    "name": "jobquest_prepare_resume",
    "description": (
        "Prepare deterministic Resume Intelligence context and the Hermes "
        "prompt/evidence contract. Hermes Agent must generate all reasoning, "
        "LLM execution, structured results and any correction. This tool "
        "persists the request and ledger; it never calls a model."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "candidate": {"type": "object"},
            "preferences": {"type": "object"},
            "resume_text": {"type": "string"},
            "resume_path": {"type": "string"},
            "resume_reference": {"type": "string"},
            "resume_evidence": {"type": "object"},
            "opportunities": {"type": "array"},
            "opportunities_json": {"type": "string"},
            "level": {"type": "integer", "minimum": 1, "maximum": 2},
            "research_brief": {"type": "object"},
            "target_roles": {"type": "array", "items": {"type": "string"}},
            "adjacent_specialisations": {"type": "array", "items": {"type": "string"}},
            "data_dir": {"type": "string"},
            "postgres": {"type": "boolean"},
        },
        "required": ["run_id", "candidate", "preferences"],
    },
}


JOBQUEST_SUBMIT_RESUME = {
    "name": "jobquest_submit_resume",
    "description": (
        "Validate and persist a Hermes-generated Resume Intelligence result "
        "against the prepared contract using idempotency and the "
        "one-correction bound. Invalid results return a structured correction "
        "request; this tool never generates the correction. It never calls a "
        "model."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "completion": {
                "type": "object",
                "description": "Hermes completion mapping with non-empty content",
            },
            "correction_attempt": {"type": "integer", "minimum": 0, "maximum": 1},
            "data_dir": {"type": "string"},
        },
        "required": ["run_id", "completion"],
    },
}
