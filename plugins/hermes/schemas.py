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


JOBQUEST_SUBMIT_CONTINUATION_ASSESSMENT = {
    "name": "jobquest_submit_continuation_assessment",
    "description": (
        "Validate and persist L2 submissions against the explicitly approved "
        "five-opportunity continuation scope revision. This path reuses the "
        "persisted raw listings, opportunity identities and L1 rows captured in "
        "that revision; it never re-imports, re-resolves identities, reruns L1 "
        "or calls a model. Any raw, provenance or L1 change is rejected before "
        "a write. PRELIMINARY/FINAL submissions are not accepted here."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "run_id": {"type": "string"},
            "expected_scope_id": {
                "type": "string",
                "description": "The original prepared scope id (not the continuation id).",
            },
            "expected_context_fingerprint": {"type": "string"},
            "expected_raw_listing_ids": {"type": "array", "items": {"type": "string"}},
            "expected_opportunity_ids": {"type": "array", "items": {"type": "string"}},
            "expected_l1_ids": {
                "type": "object",
                "description": "Mapping opportunity_id to the persisted L1 row id.",
            },
            "candidate": {"type": "object"},
            "preferences": {"type": "object"},
            "manifest": {"type": "string"},
            "submissions": {
                "type": "array",
                "description": "L2-only objects with opportunity_id and l2.",
            },
        },
        "required": [
            "run_id",
            "expected_scope_id",
            "expected_context_fingerprint",
            "expected_raw_listing_ids",
            "expected_opportunity_ids",
            "expected_l1_ids",
            "candidate",
            "preferences",
            "manifest",
            "submissions",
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


JOBQUEST_DATABASE_HEALTH = {
    "name": "jobquest_database_health",
    "description": (
        "Read-only PostgreSQL connectivity and schema identity through the "
        "JobQuest CLI bridge. Returns database, user, server_version, "
        "schema_migrations, schema_version, and persistence_mode. Accepts an "
        "empty object only and never returns DSNs, passwords, PGPASSFILE "
        "paths, or credentials."
    ),
    "parameters": {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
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
            "execution_id": {
                "type": "string",
                "description": (
                    "Optional isolated Resume Intelligence execution identifier. "
                    "When set for a fresh recovery execution, supersedes_execution "
                    "must identify the exhausted prior execution and audit artifacts."
                ),
            },
            "supersedes_execution": {
                "type": "object",
                "description": (
                    "Required with a fresh execution_id. Contains the prior run_id, "
                    "optional prior execution_id, and verified audit_artifacts "
                    "(relative path, SHA-256, and ledger_attempt or disposition)."
                ),
            },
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
            "execution_id": {
                "type": "string",
                "description": "The execution_id returned by jobquest_prepare_resume, when present.",
            },
            "completion": {
                "type": "object",
                "description": (
                    "Hermes completion mapping. content may be a JSON string or "
                    "native JSON object; both are serialized then passed through "
                    "the same strict Resume Intelligence validator."
                ),
                "properties": {
                    "content": {
                        "anyOf": [
                            {"type": "string"},
                            {"type": "object"},
                        ],
                    },
                },
                "required": ["content"],
            },
            "correction_attempt": {"type": "integer", "minimum": 0, "maximum": 1},
            "data_dir": {"type": "string"},
        },
        "required": ["run_id", "completion"],
    },
}
