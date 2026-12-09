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
