"""Native Hermes plugin registration for JobQuest."""

from . import schemas, tools


def register(ctx):
    """Register JobQuest tools with Hermes."""

    handlers = tools.build_handlers(ctx.state)

    ctx.register_tool(
        name="jobquest_search",
        toolset="jobquest",
        schema=schemas.JOBQUEST_SEARCH,
        handler=handlers["jobquest_search"],
    )

    ctx.register_tool(
        name="jobquest_resume",
        toolset="jobquest",
        schema=schemas.JOBQUEST_RESUME,
        handler=handlers["jobquest_resume"],
    )

    ctx.register_tool(
        name="jobquest_expand",
        toolset="jobquest",
        schema=schemas.JOBQUEST_EXPAND,
        handler=handlers["jobquest_expand"],
    )

    ctx.register_tool(
        name="jobquest_prepare_resume",
        toolset="jobquest",
        schema=schemas.JOBQUEST_PREPARE_RESUME,
        handler=handlers["jobquest_prepare_resume"],
    )

    ctx.register_tool(
        name="jobquest_submit_resume",
        toolset="jobquest",
        schema=schemas.JOBQUEST_SUBMIT_RESUME,
        handler=handlers["jobquest_submit_resume"],
    )

    ctx.register_tool(
        name="jobquest_prepare_assessment",
        toolset="jobquest",
        schema=schemas.JOBQUEST_PREPARE_ASSESSMENT,
        handler=handlers["jobquest_prepare_assessment"],
    )

    ctx.register_tool(
        name="jobquest_submit_assessment",
        toolset="jobquest",
        schema=schemas.JOBQUEST_SUBMIT_ASSESSMENT,
        handler=handlers["jobquest_submit_assessment"],
    )

    ctx.register_tool(
        name="jobquest_submit_continuation_assessment",
        toolset="jobquest",
        schema=schemas.JOBQUEST_SUBMIT_CONTINUATION_ASSESSMENT,
        handler=handlers["jobquest_submit_continuation_assessment"],
    )

    ctx.register_tool(
        name="jobquest_assessment_status",
        toolset="jobquest",
        schema=schemas.JOBQUEST_ASSESSMENT_STATUS,
        handler=handlers["jobquest_assessment_status"],
    )

    ctx.register_tool(
        name="jobquest_database_health",
        toolset="jobquest",
        schema=schemas.JOBQUEST_DATABASE_HEALTH,
        handler=handlers["jobquest_database_health"],
    )

    ctx.register_tool(
        name="jobquest_protect_historical_assessments",
        toolset="jobquest",
        schema=schemas.JOBQUEST_PROTECT_HISTORICAL_ASSESSMENTS,
        handler=handlers["jobquest_protect_historical_assessments"],
    )

    ctx.register_tool(
        name="jobquest_finalize_assessment",
        toolset="jobquest",
        schema=schemas.JOBQUEST_FINALIZE_ASSESSMENT,
        handler=handlers["jobquest_finalize_assessment"],
    )
