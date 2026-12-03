"""A live model turn changes a workspace file; after a page reload the chat's undo button puts the file back.

[INPUT]
- cdp_chat.mcp_ui::McpChatSession (POS: Chat UI session backed by the Chrome DevTools MCP mux owner model)
- dev_gate.contract::EvaluateIntent (POS: Dev Gate contract SSOT for Chrome MCP E2E orchestration)
- tests.support.chrome_live_agent_chat::LiveAgentChat, text_of (POS: One agent chat of a LIVE Chrome node)
- tests.support.chrome_revert_live_page (POS: Page scripts of the live revert and rewind flows)
- tests.support.chrome_revert_live_turn::wait_turn_end (POS: Turn waiter of the live revert and rewind flows)
- tests.support.e2e_runtime_guard::E2EResourceLedger (POS: LIVE Chrome E2E runtime guard)

[OUTPUT]
- RevertLiveScenario: the turn asked of the model, the file before and after it, and what the undo list and review diff must show
- run_revert_live_scenario(): agent, chat, real model turn, page reload, undo through the UI, file back to its state before the turn

[POS]
Revert-files LIVE Chrome flow. It runs a scenario on a live agent chat (real model turn, page reload, undo through the UI) and checks
that the file is back to its state before the turn.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

_LIB = Path(__file__).resolve().parents[3] / "scripts" / "dev" / "lib"
if str(_LIB) not in sys.path:
    sys.path.insert(0, str(_LIB))

from cdp_chat.mcp_ui import McpChatSession  # noqa: E402
from dev_gate.contract import EvaluateIntent  # noqa: E402

from tests.support.chrome_live_agent_chat import LiveAgentChat, text_of  # noqa: E402
from tests.support.chrome_revert_live_page import (  # noqa: E402
    CLICK_CONFIRM_JS,
    HOOK_RESYNC_JS,
    HYDRATE_JS,
    SUCCESS_STATE_JS,
    UNDO_BUTTON_JS,
    evaluate,
    expand_diff_script,
    open_popover_script,
    poll_until_ready,
    probe_changes_script,
)
from tests.support.chrome_revert_live_turn import wait_turn_end  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger  # noqa: E402

# The badge counts files, not writes: a file written twice in the turn is one change.
_ONE_FILE_TITLE = re.compile(r"Undo 1 file change|撤销 1 个文件变更")


@dataclass(frozen=True)
class RevertLiveScenario:
    """One live node: what the model is asked to do and what the undo must restore."""

    name: str
    filename: str
    prompt: str
    agent_prompt: str
    done_token: str
    # The file's text before the turn; None when the turn creates the file.
    before: str | None
    # The file's text when the turn is over (the model's trailing newline does not count).
    after: str
    # File tool calls the turn must have made for the scenario to be the one the node names.
    file_tool_calls: int
    # Lines the expanded review diff must show; empty when the file has no diff (a created file).
    diff_lines: tuple[str, ...] = ()


def _snapshot_files(workspace: Path) -> dict[str, list[str]]:
    """The snapshot files the workspace holds per session, for the failure message of a changes list that came back empty."""
    snapshots = workspace / ".myrm" / "snapshots"
    if not snapshots.is_dir():
        return {}
    return {
        session.name: sorted(entry.name for entry in session.iterdir())
        for session in sorted(snapshots.iterdir())
        if session.is_dir()
    }


class _LiveRevertRun:
    """The steps of one node, sharing its scenario and its live agent chat."""

    def __init__(self, scenario: RevertLiveScenario, ledger: E2EResourceLedger) -> None:
        self.scenario = scenario
        self.live = LiveAgentChat(f"revert_{scenario.name}", ledger)

    def assert_state_after_turn(self, file_path: Path, calls: int, reply: str) -> None:
        scenario = self.scenario
        assert text_of(file_path).strip() == scenario.after.strip(), (
            f"turn ended but {scenario.filename} is not what the scenario expects: content={text_of(file_path)!r} assistant={reply[:400]!r}"
        )
        assert calls >= scenario.file_tool_calls, (
            f"the model made {calls} file tool call(s), the scenario needs {scenario.file_tool_calls}: assistant={reply[:400]!r}"
        )

    def assert_state_before_turn(self, file_path: Path) -> None:
        if self.scenario.before is None:
            assert not file_path.exists(), f"created file must not exist pre-turn: {file_path}"
        else:
            assert text_of(file_path) == self.scenario.before, (
                f"fixture file differs from the scenario's pre-turn text: {file_path}"
            )

    def assert_restored(self, file_path: Path) -> None:
        if self.scenario.before is None:
            assert not file_path.exists(), f"created file not removed by revert: {file_path} content={text_of(file_path)!r}"
        else:
            assert text_of(file_path) == self.scenario.before, (
                f"file not back to its pre-turn text after revert: {text_of(file_path)!r}"
            )

    async def reload_and_list_changes(self, chat: McpChatSession, chat_id: str, file_path: Path) -> None:
        """Reloads the page and asks the changes endpoint as the undo button does: it must list the file once, by its first change."""
        scenario = self.scenario
        # The undo button resolves the turn by requestMessageId, which only a reloaded page restores from the stored row.
        await self.live.reload_chat(chat, chat_id)
        await evaluate(chat, HOOK_RESYNC_JS, recv_timeout=10.0)
        hydrated = await poll_until_ready(chat, HYDRATE_JS, timeout_sec=60.0, what="hydrate with requestMessageId")
        assert hydrated.get("isRPrefix") is True, f"requestMessageId must be an r- prefixed request id after reload: {hydrated}"

        probe = await evaluate(chat, probe_changes_script(scenario.filename), intent=EvaluateIntent.AGENT_SUBMIT)
        self.live.trace("probed", json.dumps(probe, ensure_ascii=False)[:300])
        snapshots = json.dumps(_snapshot_files(file_path.parent))
        assert probe.get("ok") is True, (
            f"the changes endpoint listed no change of the file: probe={probe}; snapshot files={snapshots}"
        )
        items = probe.get("items")
        assert isinstance(items, list) and len(items) == 1, (
            f"a file written {scenario.file_tool_calls}x must be listed once: {probe}"
        )
        first = items[0]
        expected_operation = "create" if scenario.before is None else "modify"
        assert isinstance(first, dict) and first.get("operation") == expected_operation, (
            f"the list must name the first change: {probe}"
        )

    async def undo_through_the_ui(self, chat: McpChatSession, file_path: Path) -> None:
        scenario = self.scenario
        trace = self.live.trace
        button = await evaluate(chat, UNDO_BUTTON_JS)
        trace("undo_button", json.dumps(button, ensure_ascii=False)[:200])
        assert button.get("ready") is True, button
        assert _ONE_FILE_TITLE.search(str(button.get("title"))), (
            f"the undo button must announce exactly one file change: {button}"
        )

        popover = await evaluate(chat, open_popover_script(scenario.filename), intent=EvaluateIntent.AGENT_SUBMIT)
        trace("popover", json.dumps(popover, ensure_ascii=False)[:200])
        assert popover.get("ready") is True, json.dumps(popover, ensure_ascii=False)
        assert popover.get("rows") == 1, f"the popover must list the file once: {popover}"

        if scenario.diff_lines:
            expanded = await evaluate(chat, expand_diff_script(scenario.diff_lines), intent=EvaluateIntent.AGENT_SUBMIT)
            trace("diff_expanded", json.dumps(expanded, ensure_ascii=False)[:300])
            assert expanded.get("ready") is True, f"the review diff must show the turn's whole change: {expanded}"

        confirmed = await evaluate(chat, CLICK_CONFIRM_JS, intent=EvaluateIntent.AGENT_SUBMIT)
        assert confirmed.get("clicked") is True, confirmed
        await poll_until_ready(chat, SUCCESS_STATE_JS, timeout_sec=30.0, what="undo success (app_resync_required)")
        self.assert_restored(file_path)
        trace("restore_ok")

    async def flow(self, chat: McpChatSession) -> None:
        scenario = self.scenario
        live = self.live
        live.trace("flow_start")
        chat_id, seed_path = await live.open_chat(chat)
        file_path = seed_path.parent / scenario.filename
        self.assert_state_before_turn(file_path)

        chat_id = await live.send_first_turn(chat, scenario.prompt, chat_id)
        turn = await wait_turn_end(
            chat,
            chat_id,
            api_url=live.api_base,
            done_token=scenario.done_token,
            file_tool_calls=scenario.file_tool_calls,
            trace=live.trace,
        )
        self.assert_state_after_turn(file_path, turn.file_tool_calls, turn.reply)
        live.trace("turn_done", f"calls={turn.file_tool_calls}")
        await self.reload_and_list_changes(chat, chat_id, file_path)
        await self.undo_through_the_ui(chat, file_path)
        live.ledger.register("chat", chat_id)


async def run_revert_live_scenario(scenario: RevertLiveScenario, ledger: E2EResourceLedger) -> None:
    """Runs one live revert scenario end to end; fails the node when a step does not hold."""
    run = _LiveRevertRun(scenario, ledger)
    await run.live.run(label=f"RevertFiles LIVE {scenario.name}", system_prompt=scenario.agent_prompt, flow=run.flow)
