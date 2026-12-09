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
