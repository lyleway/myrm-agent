"""The arm switch: what each arm does to the routing of the benchmark process, and that nothing outlives the block."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

from myrm_agent_harness.agent._factory import mcp_routing
from myrm_agent_harness.toolkits.mcp.config import MCPConfig
from tests.performance.ptc_bench.arms import Arm, parse_arms, routing_arm
from tests.performance.ptc_bench.catalog import build_catalog
from tests.performance.ptc_bench.sources import stdio_fleet
from tests.performance.ptc_bench.volumes import measure_arm


class TestParseArms:
    def test_keeps_the_given_order(self) -> None:
        assert parse_arms("only, off,auto") == [Arm.ONLY, Arm.OFF, Arm.AUTO]

    @pytest.mark.parametrize("text", ["off", "off,off", "off,bogus", ""])
    def test_refuses_fewer_than_two_distinct_known_arms(self, text: str) -> None:
        with pytest.raises(ValueError):
            parse_arms(text)


class TestRoutingArm:
    def test_off_lifts_both_limits(self) -> None:
        config = MCPConfig(name="big", type="stdio", command="unused", args=[])
        oversize = mcp_routing._DirectServerBundle(config, (), mcp_routing.AGGREGATE_DIRECT_TOKEN_BUDGET + 1)
        assert mcp_routing.demote_direct_servers_over_budget([oversize]) == ([], [config])
        with routing_arm(Arm.OFF):
            assert sys.maxsize == mcp_routing.PTC_OVERHEAD_MULTIPLIER
            assert mcp_routing.demote_direct_servers_over_budget([oversize]) == ([oversize], [])

    def test_only_removes_the_per_server_allowance(self) -> None:
        with routing_arm(Arm.ONLY):
            assert mcp_routing.PTC_OVERHEAD_MULTIPLIER == 0

    def test_auto_is_production(self) -> None:
        multiplier, demote = mcp_routing.PTC_OVERHEAD_MULTIPLIER, mcp_routing.demote_direct_servers_over_budget
        with routing_arm(Arm.AUTO):
            assert multiplier == mcp_routing.PTC_OVERHEAD_MULTIPLIER
            assert mcp_routing.demote_direct_servers_over_budget is demote

    @pytest.mark.parametrize("arm", list(Arm))
    def test_nothing_outlives_the_block(self, arm: Arm) -> None:
        multiplier, demote = mcp_routing.PTC_OVERHEAD_MULTIPLIER, mcp_routing.demote_direct_servers_over_budget
        with routing_arm(arm):
            pass
        assert multiplier == mcp_routing.PTC_OVERHEAD_MULTIPLIER
        assert mcp_routing.demote_direct_servers_over_budget is demote

    def test_a_failing_block_still_restores_production_routing(self) -> None:
        multiplier = mcp_routing.PTC_OVERHEAD_MULTIPLIER
        with pytest.raises(RuntimeError), routing_arm(Arm.ONLY):
            raise RuntimeError("the agent failed to build")
        assert multiplier == mcp_routing.PTC_OVERHEAD_MULTIPLIER


@pytest.mark.integration
class TestRoutingOverRealServers:
    """Real child-process MCP servers routed under each arm: the arms differ in where a server's tools end up."""

    async def test_a_small_server_is_direct_unless_every_server_is_forced_to_ptc(self, tmp_path: Path) -> None:
        async with stdio_fleet({"small": build_catalog(20)}, tmp_path) as configs:
            volumes = {arm: (await measure_arm(arm, configs)).volume for arm in Arm}
        assert (volumes[Arm.OFF].direct_tools, volumes[Arm.OFF].ptc_servers) == (20, 0)
        assert (volumes[Arm.AUTO].direct_tools, volumes[Arm.AUTO].ptc_servers) == (20, 0)
        assert (volumes[Arm.ONLY].direct_tools, volumes[Arm.ONLY].ptc_servers) == (0, 1)

    async def test_a_large_server_is_ptc_under_auto_and_only_but_direct_when_off(self, tmp_path: Path) -> None:
        async with stdio_fleet({"large": build_catalog(160)}, tmp_path) as configs:
            volumes = {arm: (await measure_arm(arm, configs)).volume for arm in Arm}
        assert (volumes[Arm.OFF].direct_tools, volumes[Arm.OFF].ptc_servers) == (160, 0)
        assert (volumes[Arm.AUTO].direct_tools, volumes[Arm.AUTO].ptc_servers) == (0, 1)
        assert replace(volumes[Arm.AUTO], arm=Arm.ONLY.value) == volumes[Arm.ONLY]
