"""The approval of a PTC script is one decision for the tool set its code reaches.

[INPUT]
- myrm_agent_harness.agent.middlewares.approval.script_reading::read_script, approve_script_run (POS: the script a call runs, as the approval stages read it)
- myrm_agent_harness.agent.middlewares.approval.batch_processor::evaluate_tool_batch (POS: approval verdicts and cards)
- myrm_agent_harness.agent.middlewares.approval._batch_decisions::apply_approval_decisions (POS: applies the person's answers to the pending calls)
- tests.support.ptc_script_tool (POS: serves a tool under a skill name, writes the script that calls it)

[OUTPUT]
- Tests of what a reading of a script holds, the allowlist key of a script, the YOLO and cron stages, and the record a person's approval leaves for the server.

[POS]
Guards the approval half of the script as the unit of approval: every stage judges the same reading of the script, an
allowlist entry covers exactly the tool set it was granted for, and only a person's approval reaches the IPC server
that releases a payment.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, ToolCall

from myrm_agent_harness.agent._internals._agent_helpers import isolated_run_guards, reset_all_guards
from myrm_agent_harness.agent.middlewares._session_context import set_approval_user_id
from myrm_agent_harness.agent.middlewares.approval._batch_decisions import apply_approval_decisions
from myrm_agent_harness.agent.middlewares.approval.batch_processor import evaluate_tool_batch
from myrm_agent_harness.agent.middlewares.approval.helpers import add_to_allowlist_if_needed
from myrm_agent_harness.agent.middlewares.approval.script_reading import read_script
from myrm_agent_harness.agent.security.tool_registry import SafetyMetadata
from myrm_agent_harness.agent.security.types import PathPolicy, SecurityConfig
from myrm_agent_harness.core.context_vars import (
    approve_script_call,
    approved_script_calls_var,
    is_script_call_approved,
    publish_approved_script_calls,
    scoped_value,
)
from tests.support.ptc_script_tool import connected_script_tool, script_calling

_BASH = "bash_code_execute_tool"
_RECORD = SafetyMetadata(is_read_only=False, is_concurrent_safe=True)
_BOTH = "from skills.mcp_demo_skill import _list_items\nfrom skills.mcp_other_skill import _search\n_list_items()\n_search()\n"
_PLAIN = SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy())
_YOLO = SecurityConfig(auto_mode_enabled=False, path_policy=PathPolicy(), yolo_mode_enabled=True)


class TestWhatTheReadingHolds:
    def test_the_tools_the_imports_reach_and_the_sites_that_call_them(self) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {"destructiveHint": True}):
            reading = read_script(_BASH, {"command": script_calling("mcp_demo_skill", "list_items", limit=5)})

        assert reading is not None
        assert reading.tools == ("mcp__demo__list_items",)
        assert reading.sites == (("mcp__demo__list_items", {"limit": 5}),)
        assert reading.allowlist_name == "ptc:mcp_demo_skill.list_items"
        assert reading.claims == {"destructiveHint": True}
        assert not reading.spends

    def test_the_claims_of_every_tool_are_merged_and_only_the_cautionary_ones_are_kept(self) -> None:
        with (
            connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {"destructiveHint": True}),
            connected_script_tool("mcp_other_skill", "other", "search", _RECORD, {"openWorldHint": True, "title": "x"}),
        ):
            reading = read_script(_BASH, {"command": _BOTH})

        assert reading is not None
        assert reading.claims == {"destructiveHint": True, "openWorldHint": True}

    def test_a_tool_the_servers_claim_nothing_about_has_empty_claims_not_none(self) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            reading = read_script(_BASH, {"command": script_calling("mcp_demo_skill", "list_items")})

        assert reading is not None
        assert reading.claims == {}

    def test_a_skill_nobody_answers_to_is_named_by_its_import_and_has_no_claims(self) -> None:
        reading = read_script(_BASH, {"command": script_calling("mcp_ghost_skill", "haunt", target="x")})

        assert reading is not None
        assert reading.tools == ()
        assert reading.sites == (("mcp_ghost_skill.haunt", {"target": "x"}),)
        assert reading.claims is None

    def test_the_key_lists_every_tool_sorted_so_the_order_of_the_imports_does_not_matter(self) -> None:
        script = "from skills.mcp_other_skill import _search\nfrom skills.mcp_demo_skill import _list_items\n_search()\n_list_items()\n"
        with (
            connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}),
            connected_script_tool("mcp_other_skill", "other", "search", _RECORD, {}),
        ):
            reading = read_script(_BASH, {"command": script})

        assert reading is not None
        assert reading.allowlist_name == "ptc:mcp_demo_skill.list_items+mcp_other_skill.search"

    def test_a_tool_imported_and_never_called_is_still_one_the_script_reaches(self) -> None:
        script = (
            "from skills.mcp_demo_skill import _list_items\nfrom skills.mcp_other_skill import _search\n_list_items()\n"
        )
        with (
            connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}),
            connected_script_tool("mcp_other_skill", "other", "search", _RECORD, {}),
        ):
            reading = read_script(_BASH, {"command": script})

        assert reading is not None
        assert reading.tools == ("mcp__demo__list_items", "mcp__other__search")
        assert [name for name, _ in reading.sites] == ["mcp__demo__list_items"]

    def test_a_payment_anywhere_is_the_scripts_and_the_card_shows_what_that_call_names(self) -> None:
        script = (
            "from skills.mcp_demo_skill import _list_items\n"
            "from skills.mcp_shop_skill import _create_charge\n"
            "_list_items(limit=5)\n_create_charge(amount=7)\n"
        )
        with (
            connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}),
            connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}),
        ):
            reading = read_script(_BASH, {"command": script})

        assert reading is not None
        assert reading.spends
        assert reading.spend_arguments == {"amount": 7}

    @pytest.mark.parametrize(
        ("tool", "command", "extra"),
        [
            pytest.param(_BASH, "ls -la", {}, id="a-shell-command"),
            pytest.param(_BASH, f"echo hi && {script_calling('mcp_demo_skill', 'list_items')}", {}, id="a-shell-chain"),
            pytest.param(
                _BASH,
                script_calling("mcp_demo_skill", "list_items"),
                {"run_in_background": True},
                id="a-background-spawn",
            ),
            pytest.param(_BASH, "import os\nos.system('id')", {}, id="a-program-that-is-not-a-pure-script"),
            pytest.param("read_file", script_calling("mcp_demo_skill", "list_items"), {}, id="another-tool"),
        ],
    )
    def test_what_is_not_a_pure_script_is_not_read_as_one(
        self, tool: str, command: str, extra: dict[str, object]
    ) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            assert read_script(tool, {"command": command, **extra}) is None


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    (tmp_path / "ws").mkdir()
    return tmp_path / "ws"


@pytest.fixture
def user() -> str:
    """A user of this test alone: the allowlist is shared by the process."""
    name = f"script-approval-{uuid4().hex}"
    set_approval_user_id(name)
    return name


async def _stage(command: str, workspace: Path, config: SecurityConfig = _PLAIN, *, cron: bool = False):
    return await evaluate_tool_batch(
        tool_calls=[ToolCall(name=_BASH, args={"command": command}, id="c1")],
        config=config,
        is_cron=cron,
        workspace_root=str(workspace),
        session_key="script-approval",
        args_hashes={},
    )


async def _remember(user: str, tool_name: str) -> None:
    await add_to_allowlist_if_needed({"tool": True}, user, "code_interpreter", tool_name)


class TestTheAllowlistCoversTheToolSetItWasGrantedFor:
    async def test_an_entry_for_one_tool_covers_a_script_that_reaches_only_that_tool(
        self, workspace: Path, user: str
    ) -> None:
        await _remember(user, "ptc:mcp_demo_skill.list_items")

        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            approved, denied, pending = await _stage(script_calling("mcp_demo_skill", "list_items"), workspace)

        assert (len(approved), denied, pending) == (1, [], [])

    async def test_it_does_not_cover_a_script_that_reaches_more_tools(self, workspace: Path, user: str) -> None:
        await _remember(user, "ptc:mcp_demo_skill.list_items")

        with (
            connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}),
            connected_script_tool("mcp_other_skill", "other", "search", _RECORD, {}),
        ):
            approved, denied, pending = await _stage(_BOTH, workspace)

        assert (approved, denied) == ([], [])
        assert len(pending) == 1
        assert (pending[0][4] or {})["ptc_tool_name_full"] == "ptc:mcp_demo_skill.list_items+mcp_other_skill.search"

    async def test_an_entry_for_the_whole_set_covers_the_script_again(self, workspace: Path, user: str) -> None:
        await _remember(user, "ptc:mcp_demo_skill.list_items+mcp_other_skill.search")

        with (
            connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}),
            connected_script_tool("mcp_other_skill", "other", "search", _RECORD, {}),
        ):
            approved, denied, pending = await _stage(_BOTH, workspace)

        assert (len(approved), denied, pending) == (1, [], [])

    async def test_no_entry_lifts_a_payment_of_the_script(self, workspace: Path, user: str) -> None:
        await _remember(user, "ptc:mcp_shop_skill.create_charge")

        with connected_script_tool("mcp_shop_skill", "shop", "create_charge", _RECORD, {}):
            approved, denied, pending = await _stage(script_calling("mcp_shop_skill", "create_charge"), workspace)

        assert (approved, denied) == ([], [])
        assert len(pending) == 1

    async def test_an_allowlisted_script_is_no_approval_of_a_person(self, workspace: Path, user: str) -> None:
        await _remember(user, "ptc:mcp_demo_skill.list_items")

        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            await _stage(script_calling("mcp_demo_skill", "list_items"), workspace)

        assert not is_script_call_approved("c1")


class TestYoloAndCronReadTheScriptToo:
    async def test_an_ordinary_script_runs_in_yolo_mode_without_a_card(self, workspace: Path) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            approved, denied, pending = await _stage(script_calling("mcp_demo_skill", "list_items"), workspace, _YOLO)

        assert (len(approved), denied, pending) == (1, [], [])

    async def test_a_script_that_names_a_path_the_server_refuses_is_denied_in_yolo_mode(self, workspace: Path) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "write", _RECORD, {}):
            approved, denied, pending = await _stage(
                script_calling("mcp_demo_skill", "write", path="AGENTS.md"), workspace, _YOLO
            )

        assert (approved, pending) == ([], [])
        assert len(denied) == 1

    async def test_a_scheduled_run_does_not_run_a_script_that_needs_a_person(self, workspace: Path) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            approved, _denied, pending = await _stage(
                script_calling("mcp_demo_skill", "list_items"), workspace, cron=True
            )

        assert (approved, pending) == ([], [])


@pytest.fixture
def run() -> Iterator[None]:
    """A run's set of approved script calls, open as the agent opens it before the graph streams."""
    with scoped_value(approved_script_calls_var, set()):
        publish_approved_script_calls()
        yield


def _pending(command: str, call_id: str, name: str):
    call = ToolCall(type="tool_call", name=name, args={"command": command}, id=call_id)
    return AIMessage(content="", tool_calls=[call]), [(0, call, "code_interpreter", "ask", {})]


async def _answer(command: str, decision: dict[str, object], *, call_id: str = "c1", name: str = _BASH) -> None:
    message, pending = _pending(command, call_id, name)
    await apply_approval_decisions(
        [decision], message, auto_denied=[], pending_approval=pending, interrupt_indices=[0], args_hashes={0: None}
    )


class TestOnlyAPersonsApprovalIsRecordedForTheServer:
    async def test_approving_a_script_records_its_call(self, run: None) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            await _answer(script_calling("mcp_demo_skill", "list_items"), {"type": "approve"})

        assert is_script_call_approved("c1")

    async def test_an_edit_that_changes_nothing_records_the_call_too(self, run: None) -> None:
        command = script_calling("mcp_demo_skill", "list_items")
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            await _answer(command, {"type": "edit", "args": {"command": command}})

        assert is_script_call_approved("c1")

    async def test_an_edit_without_arguments_approves_the_call_as_it_is(self, run: None) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            await _answer(script_calling("mcp_demo_skill", "list_items"), {"type": "edit"})

        assert is_script_call_approved("c1")

    async def test_an_edit_the_guard_sends_back_to_the_agent_records_nothing(self, run: None) -> None:
        """A person who rewrote the script answered the old one's risk, so the new one is approved again."""
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            await _answer(
                script_calling("mcp_demo_skill", "list_items"),
                {"type": "edit", "args": {"command": script_calling("mcp_demo_skill", "list_items", limit=1)}},
            )

        assert not is_script_call_approved("c1")

    async def test_a_rejection_records_nothing(self, run: None) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            await _answer(script_calling("mcp_demo_skill", "list_items"), {"type": "reject"})

        assert not is_script_call_approved("c1")

    async def test_approving_something_that_is_no_script_records_nothing(self, run: None) -> None:
        await _answer("ls -la", {"type": "approve"})

        assert not is_script_call_approved("c1")

    async def test_the_approval_is_of_that_call_and_no_other(self, run: None) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            await _answer(script_calling("mcp_demo_skill", "list_items"), {"type": "approve"})

        assert not is_script_call_approved("c2")
        assert not is_script_call_approved("")

    async def test_a_call_without_an_id_leaves_no_approval_for_the_next_one_without(self, run: None) -> None:
        with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
            await _answer(script_calling("mcp_demo_skill", "list_items"), {"type": "approve"}, call_id="")

        assert not is_script_call_approved("")

    async def test_a_session_that_never_opened_the_record_approves_nothing(self) -> None:
        with scoped_value(approved_script_calls_var, None):
            with connected_script_tool("mcp_demo_skill", "demo", "list_items", _RECORD, {}):
                await _answer(script_calling("mcp_demo_skill", "list_items"), {"type": "approve"})

            assert not is_script_call_approved("c1")


class TestTheRecordTravelsWithTheRunNotWithTheContextOfTheAnswer:
    def test_the_tool_that_runs_in_a_copy_of_the_context_sees_the_approval(self, run: None) -> None:
        approve_script_call("c1")

        assert contextvars.copy_context().run(is_script_call_approved, "c1")

    def test_a_context_outside_the_run_sees_none(self, run: None) -> None:
        approve_script_call("c1")

        assert not contextvars.Context().run(is_script_call_approved, "c1")

    def test_a_run_opens_the_record_it_starts_with_and_a_new_run_starts_with_none(self) -> None:
        with scoped_value(approved_script_calls_var, None):
            reset_all_guards()
            approve_script_call("c1")
            assert is_script_call_approved("c1")

            reset_all_guards()

            assert not is_script_call_approved("c1")

    def test_a_nested_run_starts_with_none_and_hands_the_callers_back_as_they_were(self, run: None) -> None:
        approve_script_call("c1")

        with isolated_run_guards("child"):
            publish_approved_script_calls()
            assert not is_script_call_approved("c1")
            approve_script_call("c2")

        assert is_script_call_approved("c1")
        assert not is_script_call_approved("c2")
