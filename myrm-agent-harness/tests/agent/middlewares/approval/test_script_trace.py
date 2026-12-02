"""The trace the approval card shows of a PTC script: tools, calls, risk order, claims, payments, paths, caps.

[INPUT]
- myrm_agent_harness.agent.middlewares.approval.script_card::script_trace (POS: the structured summary of a script, tool by tool, riskiest first)
- tests.support.ptc_script_tool::served_tools, script_of (POS: serves tools under skill names, writes the script that calls them)
- tests.support.ptc_script_trace::trace_of, tools_of, names_of, paths_of (POS: the trace of a script's source, typed)

[OUTPUT]
- Tests of what the trace lists, in what order, what it says about each tool and what it flags when it leaves something out.

[POS]
Guards the trace half of what an approver sees of a script: a person approving a multi-tool script sees one summary
read from the script's text through the reading every stage judges; the highest risk covers the whole script, and what
is left out is counted and flagged.
"""

from __future__ import annotations

import json

import pytest

from myrm_agent_harness.agent.middlewares.approval.script_card import script_trace
from myrm_agent_harness.core.security.tool_registry import MCPAnnotations
from myrm_agent_harness.runtime.checkpointing.factory import PickleSerde
from tests.support.ptc_script_tool import Call, script_of, served_tools
from tests.support.ptc_script_trace import names_of, paths_of, reading_of, tools_of, trace_of

DESTRUCTIVE: MCPAnnotations = {"destructiveHint": True}
OPEN_WORLD: MCPAnnotations = {"openWorldHint": True}
DEMO = ("mcp_demo_skill", "demo", "list_items", {})
OTHER = ("mcp_other_skill", "other", "search", {})
SHOP = ("mcp_shop_skill", "shop", "create_charge", {})


class TestTheToolsAScriptNames:
    def test_every_tool_is_listed_with_the_number_of_call_sites_that_name_it(self) -> None:
        script = script_of(
            ("mcp_demo_skill", "list_items", {}),
            ("mcp_other_skill", "search", {}),
            ("mcp_demo_skill", "list_items", {"limit": 5}),
        )
        with served_tools(DEMO, OTHER):
            trace = trace_of(script)

        assert tools_of(trace) == [
            {"tool": "mcp__demo__list_items", "calls": 2},
            {"tool": "mcp__other__search", "calls": 1},
        ]
        assert (trace["toolCount"], trace["callCount"], trace["highestRisk"], trace["truncated"]) == (
            2,
            3,
            "none",
            False,
        )

    def test_a_tool_imported_and_never_called_is_listed_with_no_calls(self) -> None:
        script = script_of(("mcp_demo_skill", "list_items", {}), imported=(("mcp_other_skill", "search"),))
        with served_tools(DEMO, OTHER):
            trace = trace_of(script)

        assert tools_of(trace) == [
            {"tool": "mcp__demo__list_items", "calls": 1},
            {"tool": "mcp__other__search", "calls": 0},
        ]
        assert trace["toolCount"] == 2
        assert trace["callCount"] == 1

    def test_an_import_no_skill_answers_to_is_listed_by_the_name_the_import_gives_it(self) -> None:
        reading = reading_of(script_of(("mcp_ghost_skill", "haunt", {})))

        assert reading.unserved == ("mcp_ghost_skill.haunt",)
        trace = script_trace(reading)
        assert tools_of(trace) == [{"tool": "mcp_ghost_skill.haunt", "calls": 1}]
        assert trace["toolCount"] == 1

    def test_a_served_and_an_unserved_import_are_both_listed(self) -> None:
        script = script_of(("mcp_demo_skill", "list_items", {}), ("mcp_ghost_skill", "haunt", {}))
        with served_tools(DEMO):
            reading = reading_of(script)

        assert reading.tools == ("mcp__demo__list_items",)
        assert reading.unserved == ("mcp_ghost_skill.haunt",)
        assert sorted(names_of(script_trace(reading))) == ["mcp__demo__list_items", "mcp_ghost_skill.haunt"]


class TestTheRiskOrder:
    def test_the_riskiest_tool_comes_first_whatever_its_name_and_however_few_calls_it_makes(self) -> None:
        script = script_of(
            ("mcp_demo_skill", "list_items", {}),
            ("mcp_demo_skill", "list_items", {}),
            ("mcp_demo_skill", "list_items", {}),
            ("mcp_web_skill", "fetch", {}),
            ("mcp_files_skill", "remove", {}),
            ("mcp_shop_skill", "create_charge", {}),
        )
        with served_tools(
            DEMO,
            ("mcp_web_skill", "web", "fetch", OPEN_WORLD),
            ("mcp_files_skill", "files", "remove", DESTRUCTIVE),
            SHOP,
        ):
            trace = trace_of(script)

        assert names_of(trace) == [
            "mcp__shop__create_charge",
            "mcp__files__remove",
            "mcp__web__fetch",
            "mcp__demo__list_items",
        ]
        assert trace["highestRisk"] == "spend"

    def test_among_equal_risks_the_tool_with_more_calls_comes_first_then_the_name(self) -> None:
        script = script_of(
            ("mcp_b_skill", "act_b", {}),
            ("mcp_a_skill", "act_a", {}),
            ("mcp_c_skill", "act_c", {}),
            ("mcp_c_skill", "act_c", {}),
        )
        with served_tools(
            ("mcp_a_skill", "a", "act_a", {}), ("mcp_b_skill", "b", "act_b", {}), ("mcp_c_skill", "c", "act_c", {})
        ):
            trace = trace_of(script)

        assert names_of(trace) == ["mcp__c__act_c", "mcp__a__act_a", "mcp__b__act_b"]

    def test_the_name_orders_equal_tools_whether_or_not_a_skill_serves_them(self) -> None:
        script = script_of(("mcp_demo_skill", "list_items", {}), ("a_ghost_skill", "haunt", {}))
        with served_tools(DEMO):
            trace = trace_of(script)

        assert names_of(trace) == ["a_ghost_skill.haunt", "mcp__demo__list_items"]

    @pytest.mark.parametrize(
        ("tool", "claims", "expected"),
        [
            pytest.param("list_items", {}, "none", id="a-server-that-claims-nothing"),
            pytest.param("list_items", OPEN_WORLD, "openWorld", id="open-world"),
            pytest.param("list_items", DESTRUCTIVE, "destructive", id="destructive"),
            pytest.param("list_items", {"destructiveHint": True, "openWorldHint": True}, "destructive", id="both"),
            pytest.param("create_charge", {}, "spend", id="a-payment-by-name"),
            pytest.param("create_charge", DESTRUCTIVE, "spend", id="a-payment-outranks-a-claim"),
        ],
    )
    def test_the_highest_risk_is_the_worst_a_tool_is(self, tool: str, claims: MCPAnnotations, expected: str) -> None:
        with served_tools(("mcp_demo_skill", "demo", tool, claims)):
            trace = trace_of(script_of(("mcp_demo_skill", tool, {})))

        assert trace["highestRisk"] == expected

    def test_a_claim_belongs_to_the_tool_its_server_made_it_about(self) -> None:
        script = script_of(
            ("mcp_demo_skill", "list_items", {}), ("mcp_files_skill", "remove", {}), ("mcp_web_skill", "fetch", {})
        )
        with served_tools(
            DEMO,
            ("mcp_files_skill", "files", "remove", {"destructiveHint": True, "openWorldHint": True}),
            ("mcp_web_skill", "web", "fetch", OPEN_WORLD),
        ):
            entries = {entry["tool"]: entry for entry in tools_of(trace_of(script))}

        assert "claims" not in entries["mcp__demo__list_items"]
        assert entries["mcp__files__remove"]["claims"] == {"destructiveHint": True, "openWorldHint": True}
        assert entries["mcp__web__fetch"]["claims"] == {"openWorldHint": True}

    def test_a_claim_a_server_made_false_is_not_shown(self) -> None:
        with served_tools(("mcp_demo_skill", "demo", "list_items", {"destructiveHint": False})):
            trace = trace_of(script_of(("mcp_demo_skill", "list_items", {})))

        assert "claims" not in tools_of(trace)[0]
        assert trace["highestRisk"] == "none"


class TestPayments:
    def test_a_tool_that_takes_an_amount_pays_whatever_it_is_called(self) -> None:
        with served_tools(DEMO):
            trace = trace_of(script_of(("mcp_demo_skill", "list_items", {"amount": 5})))

        assert tools_of(trace)[0]["spends"] is True
        assert trace["highestRisk"] == "spend"

    def test_a_payment_tool_that_is_only_imported_is_still_the_scripts_payment(self) -> None:
        with served_tools(DEMO, SHOP):
            trace = trace_of(
                script_of(("mcp_demo_skill", "list_items", {}), imported=(("mcp_shop_skill", "create_charge"),))
            )

        assert names_of(trace)[0] == "mcp__shop__create_charge"
        assert tools_of(trace)[0]["spends"] is True
        assert "spends" not in tools_of(trace)[1]

    def test_only_the_tool_that_pays_is_marked(self) -> None:
        with served_tools(DEMO, SHOP):
            trace = trace_of(
                script_of(("mcp_demo_skill", "list_items", {"limit": 5}), ("mcp_shop_skill", "create_charge", {}))
            )

        assert [entry.get("spends") for entry in tools_of(trace)] == [True, None]

    @pytest.mark.parametrize(
        "calls",
        [
            pytest.param((("mcp_demo_skill", "list_items", {}),), id="no-payment"),
            pytest.param((("mcp_demo_skill", "list_items", {"amount": 3}),), id="by-argument"),
            pytest.param((("mcp_shop_skill", "create_charge", {}),), id="by-name"),
            pytest.param((("mcp_ghost_skill", "checkout", {}),), id="an-unserved-name"),
            pytest.param((("mcp_demo_skill", "list_items", {}), ("mcp_ghost_skill", "withdraw", {})), id="mixed"),
        ],
    )
    def test_the_summary_says_spend_exactly_when_the_gates_read_a_payment(self, calls: tuple[Call, ...]) -> None:
        with served_tools(DEMO, SHOP):
            reading = reading_of(script_of(*calls))

        assert (script_trace(reading)["highestRisk"] == "spend") is reading.spends

    def test_an_unserved_import_that_is_never_called_but_is_named_like_a_payment_is_still_shown(self) -> None:
        reading = reading_of(script_of(imported=(("mcp_ghost_skill", "withdraw"),)))

        trace = script_trace(reading)
        assert reading.spends
        assert tools_of(trace) == [{"tool": "mcp_ghost_skill.withdraw", "calls": 0, "spends": True}]
        assert trace["highestRisk"] == "spend"


class TestThePathsAToolIsGiven:
    def test_the_host_files_the_literal_arguments_of_its_calls_name_are_listed_under_the_tool(self) -> None:
        script = script_of(
            ("mcp_demo_skill", "copy", {"path": "docs/a.md", "destination": "out/a.md"}),
            ("mcp_demo_skill", "copy", {"path": "docs/b.md", "destination": "out/a.md"}),
        )
        with served_tools(("mcp_demo_skill", "demo", "copy", {})):
            entry = tools_of(trace_of(script))[0]

        assert entry["paths"] == ["docs/a.md", "out/a.md", "docs/b.md"]

    def test_an_array_of_paths_is_read_as_its_files_whether_it_is_a_list_or_its_json_text(self) -> None:
        script = script_of(
            ("mcp_demo_skill", "read", {"paths": ["one.txt", "two.txt"]}),
            ("mcp_demo_skill", "read", {"paths": '["three.txt"]'}),
        )
        with served_tools(("mcp_demo_skill", "demo", "read", {})):
            entry = tools_of(trace_of(script))[0]

        assert entry["paths"] == ["one.txt", "two.txt", "three.txt"]

    def test_a_url_and_a_virtual_path_are_not_host_files(self) -> None:
        script = script_of(
            ("mcp_demo_skill", "read", {"path": "https://example.com/a.txt"}),
            ("mcp_demo_skill", "read", {"path": "/mcp/github/SKILL.md"}),
            ("mcp_demo_skill", "read", {"path": "vault://doc"}),
        )
        with served_tools(("mcp_demo_skill", "demo", "read", {})):
            entry = tools_of(trace_of(script))[0]

        assert "paths" not in entry

    def test_an_argument_that_is_not_a_literal_names_no_path(self) -> None:
        script = "from skills.mcp_demo_skill import _read\ntarget_file = 'secret.txt'\n_read(path=target_file)\n"
        with served_tools(("mcp_demo_skill", "demo", "read", {})):
            entry = tools_of(trace_of(script))[0]

        assert entry == {"tool": "mcp__demo__read", "calls": 1}

    def test_a_path_is_listed_as_the_script_typed_it(self) -> None:
        with served_tools(("mcp_demo_skill", "demo", "read", {})):
            entry = tools_of(trace_of(script_of(("mcp_demo_skill", "read", {"path": " ./notes/../a.txt "}))))[0]

        assert entry["paths"] == [" ./notes/../a.txt "]

    def test_each_tool_lists_its_own_paths(self) -> None:
        script = script_of(
            ("mcp_demo_skill", "read", {"path": "a.txt"}), ("mcp_other_skill", "write", {"path": "b.txt"})
        )
        with served_tools(("mcp_demo_skill", "demo", "read", {}), ("mcp_other_skill", "other", "write", {})):
            entries = {entry["tool"]: entry for entry in tools_of(trace_of(script))}

        assert entries["mcp__demo__read"]["paths"] == ["a.txt"]
        assert entries["mcp__other__write"]["paths"] == ["b.txt"]


class TestWhatIsLeftOutIsFlagged:
    def test_at_most_twenty_tools_are_listed_but_all_are_counted_and_the_riskiest_stays(self) -> None:
        names = [f"t{number:02d}" for number in range(24)]
        tools = [(f"mcp_{name}_skill", name, f"act_{name}", {}) for name in names]
        tools.append(("mcp_zz_skill", "zz", "act_zz", DESTRUCTIVE))
        script = script_of(*((f"mcp_{name}_skill", f"act_{name}", {}) for name in [*names, "zz"]))
        with served_tools(*tools):
            trace = trace_of(script)

        assert len(tools_of(trace)) == 20
        assert names_of(trace)[0] == "mcp__zz__act_zz"
        assert (trace["toolCount"], trace["callCount"], trace["highestRisk"], trace["truncated"]) == (
            25,
            25,
            "destructive",
            True,
        )

    def test_exactly_twenty_tools_are_a_whole_listing(self) -> None:
        names = [f"t{number:02d}" for number in range(20)]
        script = script_of(*((f"mcp_{name}_skill", f"act_{name}", {}) for name in names))
        with served_tools(*((f"mcp_{name}_skill", name, f"act_{name}", {}) for name in names)):
            trace = trace_of(script)

        assert len(tools_of(trace)) == 20
        assert trace["truncated"] is False

    def test_more_than_eight_paths_of_a_tool_are_cut_and_flagged(self) -> None:
        script = script_of(*(("mcp_demo_skill", "read", {"path": f"file{number}.txt"}) for number in range(9)))
        with served_tools(("mcp_demo_skill", "demo", "read", {})):
            trace = trace_of(script)

        assert tools_of(trace)[0]["paths"] == [f"file{number}.txt" for number in range(8)]
        assert trace["truncated"] is True

    def test_exactly_eight_paths_are_a_whole_listing(self) -> None:
        script = script_of(*(("mcp_demo_skill", "read", {"path": f"file{number}.txt"}) for number in range(8)))
        with served_tools(("mcp_demo_skill", "demo", "read", {})):
            trace = trace_of(script)

        assert len(paths_of(tools_of(trace)[0])) == 8
        assert trace["truncated"] is False

    def test_a_ninth_path_that_repeats_an_earlier_one_cuts_nothing(self) -> None:
        paths = [f"file{number}.txt" for number in range(8)]
        script = script_of(*(("mcp_demo_skill", "read", {"path": path}) for path in [*paths, paths[0]]))
        with served_tools(("mcp_demo_skill", "demo", "read", {})):
            trace = trace_of(script)

        assert tools_of(trace)[0]["paths"] == paths
        assert trace["truncated"] is False

    def test_a_path_longer_than_the_limit_is_cut_and_flagged(self) -> None:
        with served_tools(("mcp_demo_skill", "demo", "read", {})):
            trace = trace_of(script_of(("mcp_demo_skill", "read", {"path": "d/" + "x" * 400})))

        assert tools_of(trace)[0]["paths"] == ["d/" + "x" * 258]
        assert trace["truncated"] is True

    @pytest.mark.parametrize(
        ("sites", "call_count", "truncated"),
        [
            pytest.param(63, 63, False, id="below-what-the-reader-keeps"),
            pytest.param(64, 64, True, id="as-many-as-the-reader-keeps"),
            pytest.param(70, 64, True, id="more-than-it-keeps"),
        ],
    )
    def test_a_script_with_more_call_sites_than_the_reader_keeps_has_lower_bound_counts(
        self, sites: int, call_count: int, truncated: bool
    ) -> None:
        with served_tools(DEMO):
            trace = trace_of(script_of(*(("mcp_demo_skill", "list_items", {}) for _ in range(sites))))

        assert trace["callCount"] == call_count
        assert tools_of(trace)[0]["calls"] == call_count
        assert trace["truncated"] is truncated


class TestThePlainDataTheClientReceives:
    def _trace_with_everything(self) -> dict[str, object]:
        script = script_of(
            ("mcp_demo_skill", "list_items", {"path": "a.txt"}),
            ("mcp_files_skill", "remove", {"path": "b.txt"}),
            ("mcp_shop_skill", "create_charge", {}),
        )
        with served_tools(DEMO, ("mcp_files_skill", "files", "remove", DESTRUCTIVE), SHOP):
            return trace_of(script)

    def test_it_is_json(self) -> None:
        trace = self._trace_with_everything()

        assert json.loads(json.dumps(trace)) == trace

    def test_it_survives_the_checkpoint_serializer_the_product_uses(self) -> None:
        serde = PickleSerde()
        trace = self._trace_with_everything()

        assert serde.loads_typed(serde.dumps_typed(trace)) == trace

    def test_the_same_script_read_twice_gives_the_same_trace(self) -> None:
        assert self._trace_with_everything() == self._trace_with_everything()
