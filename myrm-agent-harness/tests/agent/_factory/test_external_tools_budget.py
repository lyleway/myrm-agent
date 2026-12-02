"""One schema pool for every external service, sized by the agent's window, and who loses a place in it."""

from __future__ import annotations

import itertools
import logging

import pytest

from myrm_agent_harness.agent._factory import direct_budget as direct_budget_module
from myrm_agent_harness.agent._factory.direct_budget import AGGREGATE_DIRECT_TOKEN_BUDGET, SMALL_CONTEXT_WINDOW_TOKENS
from myrm_agent_harness.agent._factory.external_tools import ExternalTools
from myrm_agent_harness.agent.sub_agents.spawn_capability import derive_readonly_capability
from myrm_agent_harness.core.security.ocap import capability_scope
from tests.support.external_routing import mcp_server, route, spec_of
from tests.support.openapi_services import endpoints_filling, endpoints_to_exceed_budget, service

_POOL = AGGREGATE_DIRECT_TOKEN_BUDGET


def _direct_names(routed: ExternalTools) -> list[str]:
    return [tool.name for tool in routed.direct_tools]


def _skill_servers(routed: ExternalTools) -> list[str]:
    return [skill.mcp.server for skill in routed.skills if skill.mcp is not None]


class TestOnePoolForBothKinds:
    @pytest.mark.parametrize(
        ("mcp_size", "sent_to_scripts"),
        [
            pytest.param(0.8, "pets", id="the-openapi-service-is-the-larger"),
            pytest.param(1.25, "big", id="the-mcp-server-is-the-larger"),
        ],
    )
    async def test_the_larger_service_goes_to_scripts_whichever_kind_it_is(self, mcp_size: float, sent_to_scripts: str):
        pets = service("pets", endpoints_filling(0.6))
        big = mcp_server("big", round(pets.direct_schema_tokens() * mcp_size))
        assert big.schema_tokens + pets.direct_schema_tokens() > _POOL
        assert max(big.schema_tokens, pets.direct_schema_tokens()) <= _POOL

        routed, _, _ = await route(spec_of(mcp=("big",), openapi=("pets",)), mcp=[big], openapi={"pets": pets})

        assert _skill_servers(routed) == [sent_to_scripts]
        assert len(routed.direct_tools) == (1 if sent_to_scripts == "pets" else len(pets.direct_tools()))

    async def test_two_services_that_fit_alone_but_not_together_lose_only_the_larger(self):
        routed, _, _ = await route(spec_of(mcp=("a", "b")), mcp=[mcp_server("a", 9_000), mcp_server("b", 8_000)])

        assert _skill_servers(routed) == ["a"]
        assert _direct_names(routed) == ["mcp__b__read"]

    async def test_a_single_service_up_to_the_whole_pool_is_bound_directly(self):
        routed, _, _ = await route(spec_of(mcp=("a",)), mcp=[mcp_server("a", 12_000)])

        assert routed.skills == []
        assert _direct_names(routed) == ["mcp__a__read"]

    async def test_a_single_service_over_the_pool_goes_to_scripts(self):
        routed, _, _ = await route(spec_of(mcp=("a",)), mcp=[mcp_server("a", _POOL + 1)])

        assert _skill_servers(routed) == ["a"]
        assert routed.direct_tools == []

    async def test_many_small_services_that_fit_together_are_all_bound_directly(self):
        names = tuple(f"s{n}" for n in range(5))

        routed, _, _ = await route(spec_of(mcp=names), mcp=[mcp_server(name, _POOL // 5) for name in names])

        assert routed.skills == []
        assert len(routed.direct_tools) == 5

    async def test_a_total_over_the_pool_loses_exactly_one_service_however_it_is_split(self):
        """A provider that splits its tools over more servers neither gets more of them bound nor loses more."""
        for sizes in ([_POOL + 1_000], [(_POOL + 1_000) // 2] * 2, [(_POOL + 1_000) // 5] * 5):
            names = tuple(f"s{n}" for n in range(len(sizes)))
            routed, _, _ = await route(
                spec_of(mcp=names), mcp=[mcp_server(name, size) for name, size in zip(names, sizes, strict=True)]
            )

            assert len(routed.skills) == 1, sizes
            assert len(routed.direct_tools) == len(sizes) - 1, sizes

    async def test_the_order_of_the_services_does_not_change_which_go_to_scripts(self):
        sizes = {"a": 4_000, "b": 9_000, "c": 5_000, "d": 6_000}
        outcomes = set()
        for order in itertools.permutations(sizes):
            routed, _, _ = await route(spec_of(mcp=order), mcp=[mcp_server(name, sizes[name]) for name in order])
            outcomes.add(frozenset(_skill_servers(routed)))

        assert outcomes == {frozenset({"b"})}


class TestOpenAPIServicesInThePool:
    async def test_a_service_that_alone_exceeds_the_pool_is_offered_as_a_skill_with_a_function_per_endpoint(self):
        heavy = service("heavy", endpoints_to_exceed_budget())

        routed, _, _ = await route(spec_of(openapi=("heavy",)), openapi={"heavy": heavy})

        assert routed.direct_tools == []
        assert [skill.name for skill in routed.skills] == ["mcp_heavy_skill"]
        skill = routed.skills[0]
        assert skill.mcp is not None
        assert len(skill.mcp.tools) == heavy.endpoint_count

    async def test_services_are_demoted_one_by_one_until_the_rest_fit(self):
        count = endpoints_to_exceed_budget()
        first, second, third = service("first", count - 1), service("second", count - 1), service("third", 1)

        routed, _, _ = await route(
            spec_of(openapi=("first", "second", "third")),
            openapi={"first": first, "second": second, "third": third},
        )

        assert [skill.name for skill in routed.skills] == ["mcp_first_skill", "mcp_second_skill"]
        assert _direct_names(routed) == ["third_op0"]

    async def test_a_service_that_fits_is_never_demoted_with_one_that_does_not(self):
        routed, _, _ = await route(
            spec_of(openapi=("heavy", "light")),
            openapi={"heavy": service("heavy", endpoints_to_exceed_budget()), "light": service("light", 1)},
        )

        assert [skill.name for skill in routed.skills] == ["mcp_heavy_skill"]
        assert _direct_names(routed) == ["light_op0"]

    async def test_the_skills_follow_the_order_of_the_configs_not_the_order_of_demotion(self):
        count = endpoints_to_exceed_budget()
        zeta, alpha = service("zeta", count), service("alpha", count + 4)
        assert alpha.direct_schema_tokens() > zeta.direct_schema_tokens()

        routed, _, _ = await route(spec_of(openapi=("zeta", "alpha")), openapi={"zeta": zeta, "alpha": alpha})

        assert [skill.name for skill in routed.skills] == ["mcp_zeta_skill", "mcp_alpha_skill"]

    @pytest.mark.parametrize(("budget_margin", "offered_to_scripts"), [(0, False), (-1, True)])
    async def test_the_pool_is_met_by_exactly_its_size_and_missed_by_one_token(
        self, monkeypatch: pytest.MonkeyPatch, budget_margin: int, offered_to_scripts: bool
    ):
        edge = service("edge", 3)
        monkeypatch.setattr(
            direct_budget_module, "AGGREGATE_DIRECT_TOKEN_BUDGET", edge.direct_schema_tokens() + budget_margin
        )

        routed, _, _ = await route(spec_of(openapi=("edge",)), openapi={"edge": edge})

        assert ([skill.name for skill in routed.skills], len(routed.direct_tools)) == (
            (["mcp_edge_skill"], 0) if offered_to_scripts else ([], 3)
        )


class TestTheWindowSizesThePool:
    @pytest.mark.parametrize("window", [None, SMALL_CONTEXT_WINDOW_TOKENS + 1, 64_000, 128_000])
    async def test_a_window_that_is_unknown_or_not_small_gets_the_standard_pool(self, window: int | None):
        routed, _, _ = await route(spec_of(mcp=("a",)), context_window=window, mcp=[mcp_server("a", 12_000)])

        assert _direct_names(routed) == ["mcp__a__read"]
        assert routed.skills == []

    @pytest.mark.parametrize("window", [8_192, 16_000, SMALL_CONTEXT_WINDOW_TOKENS])
    async def test_a_known_small_window_binds_no_service_directly_when_scripts_can_run(self, window: int):
        routed, _, _ = await route(
            spec_of(mcp=("tiny",), openapi=("pets",)),
            context_window=window,
            mcp=[mcp_server("tiny", 100)],
            openapi={"pets": service("pets", 1)},
        )

        assert routed.direct_tools == []
        assert sorted(_skill_servers(routed)) == ["pets", "tiny"]

    async def test_a_small_window_without_scripts_keeps_every_service_direct_and_refuses_nothing(self):
        routed, _, _ = await route(
            spec_of(mcp=("tiny",)), script_execution=False, context_window=8_192, mcp=[mcp_server("tiny", 100)]
        )

        assert _direct_names(routed) == ["mcp__tiny__read"]
        assert routed.skills == []

    async def test_a_small_window_child_that_may_not_execute_code_keeps_its_tools(self):
        with capability_scope(derive_readonly_capability("explorer")):
            routed, _, _ = await route(spec_of(mcp=("tiny",)), context_window=8_192, mcp=[mcp_server("tiny", 100)])

        assert _direct_names(routed) == ["mcp__tiny__read"]

    async def test_the_decision_is_logged_with_the_budget_and_the_window_that_set_it(
        self, caplog: pytest.LogCaptureFixture
    ):
        with caplog.at_level(logging.INFO):
            await route(spec_of(mcp=("tiny",)), context_window=8_192, mcp=[mcp_server("tiny", 100)])

        assert "budget 0 tokens (window 8192)" in caplog.text
        assert "['tiny']" in caplog.text
