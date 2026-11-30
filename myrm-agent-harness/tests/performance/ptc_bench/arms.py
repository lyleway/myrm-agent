"""The three arms of the end-to-end comparison and the switch that realises them in this process only.

[INPUT]
- agent._factory.mcp_routing (POS: the per-server and aggregate schema thresholds that send an MCP server to direct tools or to a PTC skill)

[OUTPUT]
- Arm: ``off`` (every MCP server direct), ``auto`` (production routing), ``only`` (every MCP server through PTC)
- routing_arm(): context in which routing follows the arm; agents built inside it keep that surface afterwards

[POS]
The benchmark's comparison switch. It rewrites the routing thresholds of the running benchmark process and nothing else:
no configuration key, environment variable or production code path carries an arm, so a deployment cannot be put on one
by accident and the whole switch goes away with this package. Routing happens when an agent is built, so build inside
the context; the patch is process-wide, so build one arm at a time.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from enum import StrEnum
from unittest.mock import patch

from myrm_agent_harness.agent._factory import mcp_routing


class Arm(StrEnum):
    OFF = "off"
    AUTO = "auto"
    ONLY = "only"


@contextmanager
def routing_arm(arm: Arm) -> Iterator[None]:
    """Route the MCP servers of every agent built in this block as *arm* says."""
    with ExitStack() as stack:
        if arm is Arm.OFF:
            demote = mcp_routing.demote_direct_servers_over_budget
            stack.enter_context(patch.object(mcp_routing, "PTC_OVERHEAD_MULTIPLIER", sys.maxsize))
            stack.enter_context(
                patch.object(
                    mcp_routing,
                    "demote_direct_servers_over_budget",
                    lambda bundles, budget=sys.maxsize: demote(bundles, budget),
                )
            )
        elif arm is Arm.ONLY:
            stack.enter_context(patch.object(mcp_routing, "PTC_OVERHEAD_MULTIPLIER", 0))
        yield


def parse_arms(text: str) -> Sequence[Arm]:
    """The arms of a ``--arms off,auto,only`` argument, in the order given and each once."""
    arms = [Arm(name.strip()) for name in text.split(",") if name.strip()]
    if len(set(arms)) != len(arms) or len(arms) < 2:
        raise ValueError(f"need at least two distinct arms, got {text!r}")
    return arms
