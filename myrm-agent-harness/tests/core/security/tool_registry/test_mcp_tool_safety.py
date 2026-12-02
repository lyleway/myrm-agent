"""The safety records of the MCP tools an agent routed: a snapshot the running agent binds.

[INPUT]
- myrm_agent_harness.core.security.tool_registry (POS: McpToolSafety, the run's binding and resolve_safety_metadata)
- tests.support.mcp_tool_safety (POS: bind the records of tools for a block, as a run does)

[OUTPUT]
- Tests of the snapshot, of how a tool name resolves against the built-in table and the bound records, and of the
  isolation of one run's records from another's.

[POS]
Guards that a record belongs to the agent that routed the tool: no other run reads it, and nothing outlives the run
that bound it.
"""

from __future__ import annotations

import asyncio
import threading

import pytest

from myrm_agent_harness.core.security.tool_registry import (
    NO_MCP_TOOL_SAFETY,
    MCPAnnotations,
    McpToolSafety,
    SafetyMetadata,
    active_mcp_tool_safety,
    resolve_safety_metadata,
)
from tests.support.mcp_tool_safety import bound_tool_record

_NAME = "mcp__demo__act"


class TestTheSnapshot:
    def test_it_is_cut_from_the_records_it_was_made_of(self) -> None:
        source: dict[str, tuple[SafetyMetadata, MCPAnnotations]] = {
            _NAME: (SafetyMetadata(is_destructive=True), {"destructiveHint": True})
        }

        safety = McpToolSafety.of(source)
        source.clear()

        assert safety.get(_NAME) == (SafetyMetadata(is_destructive=True), {"destructiveHint": True})

    def test_it_cannot_be_written_to(self) -> None:
        safety = McpToolSafety.of({_NAME: (SafetyMetadata(), {})})

        with pytest.raises(TypeError):
            safety.records["other"] = (SafetyMetadata(), {})  # type: ignore[index]

    def test_a_name_it_holds_no_record_of_has_none(self) -> None:
        assert NO_MCP_TOOL_SAFETY.get("no_tool") is None
        assert McpToolSafety.of({_NAME: (SafetyMetadata(), {})}).get("no_tool") is None


class TestResolution:
    def test_a_recorded_tool_resolves_to_its_record(self) -> None:
        # What ``judge`` records for a tool its server declares read-only: parallel-safe, never read-only itself.
        with bound_tool_record(_NAME, SafetyMetadata(is_concurrent_safe=True)):
            resolved = resolve_safety_metadata(_NAME)

        assert resolved.is_concurrent_safe is True
        assert resolved.is_read_only is False

    def test_a_built_in_tool_keeps_its_own_entry_whatever_a_server_recorded_under_its_name(self) -> None:
        with bound_tool_record("file_read_tool", SafetyMetadata(is_destructive=True), {"destructiveHint": True}):
            resolved = resolve_safety_metadata("file_read_tool")

        assert resolved.is_read_only is True
        assert resolved.is_destructive is False

    def test_a_tool_with_no_record_resolves_to_the_fail_closed_default(self) -> None:
        resolved = resolve_safety_metadata("completely_unknown_tool_xyz")

        assert (resolved.is_read_only, resolved.is_concurrent_safe, resolved.is_destructive) == (False, False, False)

    def test_a_record_ends_with_the_block_that_bound_it(self) -> None:
        with bound_tool_record(_NAME, SafetyMetadata(is_concurrent_safe=True)):
            assert resolve_safety_metadata(_NAME).is_concurrent_safe is True

        assert active_mcp_tool_safety().get(_NAME) is None
        assert resolve_safety_metadata(_NAME).is_concurrent_safe is False


class TestOneRunNeverReadsAnothers:
    async def test_runs_in_flight_together_each_resolve_their_own_record_of_the_same_name(self) -> None:
        seen: dict[str, SafetyMetadata] = {}
        both_bound = asyncio.Event()
        bound = 0

        async def run(label: str, record: SafetyMetadata) -> None:
            nonlocal bound
            with bound_tool_record(_NAME, record):
                bound += 1
                if bound == 2:
                    both_bound.set()
                await both_bound.wait()
                seen[label] = resolve_safety_metadata(_NAME)

        await asyncio.gather(
            run("destructive", SafetyMetadata(is_destructive=True)),
            run("parallel", SafetyMetadata(is_concurrent_safe=True)),
        )

        assert (seen["destructive"].is_destructive, seen["destructive"].is_concurrent_safe) == (True, False)
        assert (seen["parallel"].is_destructive, seen["parallel"].is_concurrent_safe) == (False, True)

    def test_code_that_did_not_inherit_the_run_resolves_the_fail_closed_default(self) -> None:
        """A bare thread starts in an empty context: it must find no record, never a stale one."""
        outcome: list[SafetyMetadata] = []

        with bound_tool_record(_NAME, SafetyMetadata(is_concurrent_safe=True)):
            thread = threading.Thread(target=lambda: outcome.append(resolve_safety_metadata(_NAME)))
            thread.start()
            thread.join()

        assert outcome[0].is_concurrent_safe is False
