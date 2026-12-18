"""What the approval card shows of a PTC script: the one context both stages build and the payload that carries it.

[INPUT]
- myrm_agent_harness.agent.middlewares.approval.script_card::script_card_context, script_trace (POS: the card fields of a script, built once for every stage that holds one)
- myrm_agent_harness.agent.middlewares.approval.batch_processor::evaluate_tool_batch, build_interrupt_payload (POS: approval verdicts and the card payload)
- tests.support.ptc_script_tool::served_tools, script_of (POS: serves tools under skill names, writes the script that calls them)
- tests.support.ptc_script_trace::reading_of, trace_of, tools_of, names_of, paths_of, request_of, sent_trace_of (POS: the trace and the payload, typed)

[OUTPUT]
- Tests of the card context, of the policy and YOLO stages giving a script the same card, of a star-import script sending the payload of its named form, and of the payload that carries the trace to the client.

[POS]
Guards the card half of what an approver sees of a script: every stage that holds a script builds its card fields in
one place, and the payload sends the trace the way it sends the arguments, redacted for display, while the context
keeps what the script said.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval.batch_processor import build_interrupt_payload, evaluate_tool_batch
from myrm_agent_harness.agent.middlewares.approval.script_card import script_card_context, script_trace
from myrm_agent_harness.agent.security.types import PathPolicy, SecurityConfig
from myrm_agent_harness.core.security.tool_registry import MCPAnnotations
from tests.support.ptc_script_tool import script_of, served_tools
from tests.support.ptc_script_trace import names_of, paths_of, reading_of, request_of, sent_trace_of, tools_of, trace_of

_BASH = "bash_code_execute_tool"
_PLAIN = SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy())
_YOLO = SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy(), yolo_mode_enabled=True)
DESTRUCTIVE: MCPAnnotations = {"destructiveHint": True}
OPEN_WORLD: MCPAnnotations = {"openWorldHint": True}
DEMO = ("mcp_demo_skill", "demo", "list_items", {})
SHOP = ("mcp_shop_skill", "shop", "create_charge", {})


class TestTheCardContext:
    def test_a_script_card_carries_the_key_the_merged_claims_and_the_trace(self) -> None:
        script = script_of(("mcp_demo_skill", "list_items", {}), ("mcp_files_skill", "remove", {}))
        with served_tools(DEMO, ("mcp_files_skill", "files", "remove", DESTRUCTIVE)):
            reading = reading_of(script)
            context = script_card_context(reading)

        assert context == {
            "ptc_tool_name_full": "ptc:mcp_demo_skill.list_items+mcp_files_skill.remove",
            "ptc_annotations": {"destructiveHint": True},
            "ptc_trace": script_trace(reading),
        }

    def test_a_tool_the_servers_claim_nothing_about_leaves_the_merged_claims_empty_not_absent(self) -> None:
        with served_tools(DEMO):
            context = script_card_context(reading_of(script_of(("mcp_demo_skill", "list_items", {}))))

        assert context["ptc_annotations"] == {}

    def test_without_any_record_there_is_a_trace_and_no_claims(self) -> None:
        context = script_card_context(reading_of(script_of(("mcp_ghost_skill", "haunt", {}))))

        assert "ptc_annotations" not in context
        assert set(context) == {"ptc_tool_name_full", "ptc_trace"}


_WORKSPACE = "ws"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / _WORKSPACE).mkdir()
    return tmp_path / _WORKSPACE


async def _stage(command: str, workspace: Path, config: SecurityConfig):
    return await evaluate_tool_batch(
        tool_calls=[ToolCall(name=_BASH, args={"command": command}, id="c1")],
        config=config,
        is_cron=False,
        workspace_root=str(workspace),
        session_key="script-card",
        args_hashes={},
    )


def _card_fields(context: dict[str, object] | None) -> dict[str, object]:
    assert context is not None
    return {key: context[key] for key in ("ptc_tool_name_full", "ptc_annotations", "ptc_trace")}


class TestEveryStageBuildsTheSameCard:
    async def test_the_policy_stage_and_the_yolo_stage_give_a_script_that_pays_the_same_card(
        self, workspace: Path
    ) -> None:
        script = script_of(("mcp_demo_skill", "list_items", {"limit": 5}), ("mcp_shop_skill", "create_charge", {}))
        with served_tools(("mcp_demo_skill", "demo", "list_items", OPEN_WORLD), SHOP):
            _a, _d, by_policy = await _stage(script, workspace, _PLAIN)
            _a, _d, by_yolo = await _stage(script, workspace, _YOLO)

        assert len(by_policy) == len(by_yolo) == 1
        policy_card = _card_fields(by_policy[0][4])
        yolo_card = _card_fields(by_yolo[0][4])
        assert policy_card == yolo_card
        assert sent_trace_of(policy_card)["highestRisk"] == "spend"

    async def test_a_script_that_asks_carries_its_trace_to_the_person_in_the_payload(self, workspace: Path) -> None:
        script = script_of(
            ("mcp_demo_skill", "list_items", {"limit": 5}), ("mcp_files_skill", "remove", {"path": "old.txt"})
        )
        with served_tools(DEMO, ("mcp_files_skill", "files", "remove", DESTRUCTIVE)):
            _approved, _denied, pending = await _stage(script, workspace, _PLAIN)
            payload, _indices = build_interrupt_payload(pending, "script-card")

        assert len(pending) == 1
        request = request_of(payload)
        sent = sent_trace_of(request)
        assert request["ptc_annotations"] == {"destructiveHint": True}
        assert sent["highestRisk"] == "destructive"
        assert names_of(sent) == ["mcp__files__remove", "mcp__demo__list_items"]
        assert paths_of(tools_of(sent)[0]) == ["old.txt"]


# The fields of an action request that carry the script's own text, which differs between two spellings of one script.
_CODE_FIELDS = frozenset({"args", "atomic_actions", "command_spans"})


class TestAStarImportScriptAsksWithTheCardOfItsNamedForm:
    """The page draws a script's card from the payload, so a script that binds its tools by a star import must send
    the payload of the same script that names them: only the code it shows differs."""

    async def test_the_payload_differs_from_the_named_one_only_in_the_code_it_shows(self, workspace: Path) -> None:
        named = script_of(
            ("mcp_demo_skill", "list_items", {"limit": 5}),
            ("mcp_files_skill", "remove", {"path": "old.txt"}),
            ("mcp_shop_skill", "create_charge", {"amount": 7}),
        )
        star = (
            "from skills.mcp_demo_skill import *\nfrom skills.mcp_files_skill import *\n"
            "from skills.mcp_shop_skill import *\n"
            "list_items(limit=5)\nremove(path='old.txt')\ncreate_charge(amount=7)\n"
        )
        requests: list[dict[str, object]] = []
        with served_tools(DEMO, ("mcp_files_skill", "files", "remove", DESTRUCTIVE), SHOP):
            for command in (named, star):
                _approved, _denied, pending = await _stage(command, workspace, _PLAIN)
                assert len(pending) == 1
                requests.append(request_of(build_interrupt_payload(pending, "script-card")[0]))
        by_name, by_star = requests

        assert sent_trace_of(by_star)["highestRisk"] == "spend"
        assert set(by_star) == set(by_name)
        differing = {key for key in by_star if by_star[key] != by_name[key]}
        assert differing <= _CODE_FIELDS, f"a field beyond the script's own code differs: {differing - _CODE_FIELDS}"
        assert by_star["args"] != by_name["args"]


class TestThePayloadRedactsTheTraceForDisplay:
    def _payload_of(self, trace: dict[str, object]) -> dict[str, object]:
        call = ToolCall(name=_BASH, args={"command": "x"}, id="c1")
        payload, _ = build_interrupt_payload([(0, call, "code_interpreter", "ask", {"ptc_trace": trace})], "s")
        return request_of(payload)

    def test_a_credential_in_a_path_is_masked_and_an_invisible_character_is_spelled_out(self) -> None:
        secret = "sk-ant-api03-abcdefghijklmnopqrstuvwxyz"
        trace: dict[str, object] = {
            "tools": [{"tool": "mcp__demo__read", "calls": 1, "paths": [f"/tmp/{secret}.txt", "/tmp/a\u200bb.txt"]}],
            "toolCount": 1,
            "callCount": 1,
            "highestRisk": "none",
            "truncated": False,
        }

        masked, spelled = paths_of(tools_of(sent_trace_of(self._payload_of(trace)))[0])

        assert secret not in masked
        assert masked.startswith("/tmp/") and masked.endswith(".txt")
        assert spelled == "/tmp/a\\u{200B}b.txt"

    def test_an_ordinary_trace_passes_through_unchanged(self) -> None:
        with served_tools(DEMO, ("mcp_files_skill", "files", "remove", DESTRUCTIVE), SHOP):
            trace = trace_of(
                script_of(
                    ("mcp_demo_skill", "list_items", {"path": "docs/a.md"}),
                    ("mcp_files_skill", "remove", {}),
                    ("mcp_shop_skill", "create_charge", {}),
                )
            )

        assert self._payload_of(trace)["ptc_trace"] == trace

    def test_the_context_keeps_what_the_script_said_the_redaction_is_for_the_client_only(self) -> None:
        raw: dict[str, object] = {"tools": [{"tool": "t", "calls": 0, "paths": ["/tmp/a\u200bb.txt"]}]}
        call = ToolCall(name=_BASH, args={"command": "x"}, id="c1")
        context: dict[str, object] = {"ptc_trace": raw}

        build_interrupt_payload([(0, call, "code_interpreter", "ask", context)], "s")

        assert context["ptc_trace"] is raw
        assert paths_of(tools_of(raw)[0]) == ["/tmp/a\u200bb.txt"]

    def test_a_call_that_is_no_script_carries_no_trace(self) -> None:
        call = ToolCall(name=_BASH, args={"command": "ls"}, id="c1")

        payload, _ = build_interrupt_payload([(0, call, "shell_exec", "ask", {"high_risk": True})], "s")

        assert "ptc_trace" not in request_of(payload)

    def test_a_trace_that_is_not_a_mapping_is_not_sent(self) -> None:
        call = ToolCall(name=_BASH, args={"command": "x"}, id="c1")

        payload, _ = build_interrupt_payload([(0, call, "code_interpreter", "ask", {"ptc_trace": "broken"})], "s")

        assert "ptc_trace" not in request_of(payload)
