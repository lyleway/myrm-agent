"""The Turn1 schema budget that the MCP servers and OpenAPI services of an agent share.

[INPUT]
- (none — stdlib only: collections.abc)

[OUTPUT]
- AGGREGATE_DIRECT_TOKEN_BUDGET: the schema tokens every external service bound as tools may cost together
- SMALL_CONTEXT_WINDOW_TOKENS: a window up to this size is planned for as too small for any external tool schema
- direct_budget(): the budget of an agent with a given context window
- demote_over_budget(): the services to move to scripts so that the rest fit the budget

[POS]
The one rule that decides how many external tool schemas an agent carries in every request. MCP servers and OpenAPI
services are measured against one pool, so whether a service is bound as tools depends on what it costs together with
the rest and never on which kind it is or how a provider splits its tools across servers. A service that does not fit
is moved to scripts whole (see ``TOOL_DESIGN_STRATEGY.md`` §2.5); the largest goes first, and the order of the
services only decides between two that cost exactly the same.
"""

from __future__ import annotations

from collections.abc import Sequence

AGGREGATE_DIRECT_TOKEN_BUDGET = 15_000
"""Schema tokens all services bound as tools may cost together, MCP servers and OpenAPI services alike.

Two to three medium services (around 5K tokens each) stay direct. Every service moved to scripts adds the
``skill_select`` and file-read round trips of its own, so the pool is generous."""

SMALL_CONTEXT_WINDOW_TOKENS = 32_768
"""A window up to this size cannot carry external tool schemas.

The default tools and the system prompt already take about a quarter of such a window, and the context starts being
summarized at 40% of it: one medium service bound as tools would put every request past that point."""


def direct_budget(context_window: int | None, *, scripts_available: bool) -> int:
    """The schema tokens an agent with *context_window* may bind as tools from external services.

    A known small window gets none, so its services are reached from scripts. That holds only while scripts can
    run: without them a service moved off the tools would not be reachable at all. An unknown window gets the
    standard pool, which is the window the context management assumes for it too.
    """
    if scripts_available and context_window is not None and context_window <= SMALL_CONTEXT_WINDOW_TOKENS:
        return 0
    return AGGREGATE_DIRECT_TOKEN_BUDGET


def demote_over_budget(sizes: Sequence[int], budget: int) -> set[int]:
    """The positions of the services to move to scripts: the largest, one by one, until the rest fit *budget*.

    Of two services that cost the same, the earlier one goes first.
    """
    remaining = list(range(len(sizes)))
    total = sum(sizes)
    demoted: set[int] = set()
    while remaining and total > budget:
        largest = max(remaining, key=lambda position: sizes[position])
        remaining.remove(largest)
        demoted.add(largest)
        total -= sizes[largest]
    return demoted
