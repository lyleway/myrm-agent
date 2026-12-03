"""A live model turn creates one workspace file and edits another; after a page reload, rewinding the conversation with its files puts both back.

[INPUT]
- cdp_chat.mcp_ui::McpChatSession (POS: Chat UI session backed by the Chrome DevTools MCP mux owner model)
- cdp_chat.support::chat_user_message_count (POS: Stable import surface of the E2E chat helpers)
- dev_gate.contract::EvaluateIntent (POS: Dev Gate contract SSOT for Chrome MCP E2E orchestration)
- tests.support.chrome_live_agent_chat::LiveAgentChat, text_of (POS: One agent chat of a LIVE Chrome node)
- tests.support.chrome_revert_live_page::HYDRATE_JS, evaluate, poll_until_ready (POS: Page scripts of the live revert and rewind flows)
- tests.support.chrome_revert_live_turn::wait_turn_end (POS: Turn waiter of the live revert and rewind flows)
- tests.support.chrome_rewind_files_page (POS: Page scripts of the Rewind dialog)
- tests.support.e2e_runtime_guard::E2EResourceLedger (POS: LIVE Chrome E2E runtime guard)

[OUTPUT]
- RewindFilesScenario: the turn asked of the model, whether the agent asks before it changes a file, the file it creates and the text it
  leaves in the seeded file
- run_rewind_files_scenario(): agent, chat, real model turn, page reload, rewind to the first message through the dialog, both files back

[POS]
Rewind-with-files LIVE Chrome flow. It runs a scenario on a live agent chat (real model turn, page reload, rewind to the first message
through the dialog) and checks that the created file is gone and the seeded file has its text from before the turn.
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
from cdp_chat.support import chat_user_message_count  # noqa: E402
from dev_gate.contract import EvaluateIntent  # noqa: E402

from tests.support.chrome_live_agent_chat import LiveAgentChat, text_of  # noqa: E402
from tests.support.chrome_revert_live_page import HYDRATE_JS, evaluate, poll_until_ready  # noqa: E402
from tests.support.chrome_revert_live_turn import wait_turn_end  # noqa: E402
from tests.support.chrome_rewind_files_page import CONFIRM_JS, PREVIEW_JS, open_rewind_script, outcome_script  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger  # noqa: E402

_FILES_SCOPE = re.compile(r"Conversation and files|对话和文件")
_TWO_FILES_REVERTED = re.compile(r"2 file\(s\) were reverted|已回滚 2 个文件")
_REWOUND = re.compile(r"Conversation rewound|对话已回退")
_ADDED = re.compile(r"Added|新增")
_MODIFIED = re.compile(r"Modified|修改")
# The text the seed route writes into the chat's workspace before the turn; the turn edits it and the rewind must bring it back.
_SEED_TEXT = "line_a\nline_b\nline_c\n"


@dataclass(frozen=True)
class RewindFilesScenario:
    """One live node: the turn the model is asked to do on two files and what each file holds when it is over."""

    name: str
    agent_prompt: str
    prompt: str
    done_token: str
    # File tool calls the turn must have made for the scenario to be the one the node names.
    file_tool_calls: int
    # The file the turn creates (it does not exist before the turn) and its text when the turn is over.
    created_filename: str
    created_text: str
    # The seeded file's text when the turn is over (the model's trailing newline does not count).
    edited_text: str
    # The agent asks before it changes a file and the node presses Approve: each approval resumes the run under the turn's message id.
    approval: bool = False


def _strings(value: object) -> list[str]:
    assert isinstance(value, list), f"a list of texts was expected, got {value!r}"
    return [str(item) for item in value]


def _assert_text(file_path: Path, expected: str, when: str) -> None:
    assert text_of(file_path).strip() == expected.strip(), (
        f"{file_path.name} {when}: content={text_of(file_path)!r}, expected {expected!r}"
    )


class _LiveRewindRun:
    """The steps of one node, sharing its scenario and its live agent chat."""

    def __init__(self, scenario: RewindFilesScenario, ledger: E2EResourceLedger) -> None:
        self.scenario = scenario
        self.live = LiveAgentChat(f"rewind_{scenario.name}", ledger, approval=scenario.approval)

    def assert_preview(self, preview: dict[str, object], seed_name: str) -> None:
        """The dialog must say, before anything is reverted, which two files it will revert and how each one changed."""
        assert preview.get("empty") is not True, (
            f"the dialog says there is nothing to revert although the turn changed two files: {preview}"
        )
        rows = _strings(preview.get("rows"))
        assert len(rows) == 2, f"the preview must list the two files the turn changed, once each: {preview}"
        created_filename = self.scenario.created_filename
        created_row = next((row for row in rows if created_filename in row), "")
        edited_row = next((row for row in rows if seed_name in row), "")
        assert _ADDED.search(created_row), f"{created_filename} must be listed as added: {preview}"
        assert _MODIFIED.search(edited_row), f"{seed_name} must be listed as modified: {preview}"
        assert any(_FILES_SCOPE.search(scope) for scope in _strings(preview.get("scopes"))), (
            f"the files scope must be on by default: {preview}"
        )

    async def rewind_first_message(self, chat: McpChatSession, chat_id: str, seed_name: str) -> None:
        """Rewinds to the first message as a user does: open the dialog, read what it says it will revert, confirm.

        The dialog's default scope is conversation and files, so the file preview is what the user is shown before the files go.
        The rewound message and all after it go: the chat keeps no user message.
        """
        trace = self.live.trace
        opened = await evaluate(chat, open_rewind_script(0), intent=EvaluateIntent.AGENT_SUBMIT)
        assert opened.get("ready") is True, f"the Rewind dialog did not open for the first user message: {opened}"
        trace("dialog_open")

        preview = await poll_until_ready(chat, PREVIEW_JS, timeout_sec=45.0, what="the rewind dialog's file preview")
        trace("preview", json.dumps(preview, ensure_ascii=False)[:400])
        self.assert_preview(preview, seed_name)

        confirmed = await evaluate(chat, CONFIRM_JS, intent=EvaluateIntent.AGENT_SUBMIT)
        assert confirmed.get("clicked") is True, f"the dialog has no confirm button: {confirmed}"
        outcome = await evaluate(chat, outcome_script(0), intent=EvaluateIntent.AGENT_SUBMIT)
        trace("outcome", json.dumps(outcome, ensure_ascii=False)[:500])
        assert outcome.get("ready") is True, f"the rewind did not close the dialog and empty the chat of user messages: {outcome}"
        toasts = " | ".join(_strings(outcome.get("toasts")))
        assert _REWOUND.search(toasts) and _TWO_FILES_REVERTED.search(toasts), (
            f"the toasts must report the rewind and two reverted files: {toasts!r}"
        )
        assert self.scenario.done_token in str(outcome.get("composer")), f"the composer must hold the rewound message: {outcome}"
        stored_users = chat_user_message_count(chat_id, api_url=self.live.api_base)
        assert stored_users == 0, f"the server must hold no user message after the first one is rewound, holds {stored_users}"

    async def flow(self, chat: McpChatSession) -> None:
        scenario = self.scenario
        live = self.live
        live.trace("flow_start")
        chat_id, seed_path = await live.open_chat(chat)
        created_path = seed_path.parent / scenario.created_filename
        _assert_text(seed_path, _SEED_TEXT, "before the turn")
        assert not created_path.exists(), f"the file the turn creates must not exist before it: {created_path}"

        chat_id = await live.send_first_turn(chat, scenario.prompt, chat_id)
        turn = await wait_turn_end(
            chat,
            chat_id,
            api_url=live.api_base,
            done_token=scenario.done_token,
            file_tool_calls=scenario.file_tool_calls,
            trace=live.trace,
            approve_parked=scenario.approval,
        )
        if scenario.approval:
            # One press per call is what makes each file change the work of its own run; a model that batched its calls would leave
            # the scenario without the second run.
            assert turn.approvals >= scenario.file_tool_calls, (
                f"each of the {scenario.file_tool_calls} file changes must wait behind its own card, the turn was approved {turn.approvals} time(s)"
            )
        _assert_text(created_path, scenario.created_text, "after the turn")
        _assert_text(seed_path, scenario.edited_text, "after the turn")
        live.trace("turn_done", f"calls={turn.file_tool_calls} approvals={turn.approvals}")

        # After a reload the chat shows its stored rows: the assistant row is named by a database id and carries the request id
        # its snapshots are filed under, which is the id the dialog's file preview must ask with.
        await live.reload_chat(chat, chat_id)
        hydrated = await poll_until_ready(chat, HYDRATE_JS, timeout_sec=60.0, what="the stored messages after the reload")
        live.trace("reloaded", json.dumps(hydrated, ensure_ascii=False)[:300])
        assert hydrated.get("isRPrefix") is True, f"requestMessageId must be an r- prefixed request id after reload: {hydrated}"
        assert hydrated.get("messageId") != hydrated.get("requestMessageId"), (
            f"a reloaded assistant row must be named by its database id, not by its request id: {hydrated}"
        )

        await self.rewind_first_message(chat, chat_id, seed_path.name)
        assert not created_path.exists(), (
            f"rewinding the first message must remove the file its turn created: {created_path} content={text_of(created_path)!r}"
        )
        assert text_of(seed_path) == _SEED_TEXT, (
            f"rewinding must bring the edited file back to its text before the turn: {text_of(seed_path)!r}"
        )
        live.trace("rewound")
        live.ledger.register("chat", chat_id)


async def run_rewind_files_scenario(scenario: RewindFilesScenario, ledger: E2EResourceLedger) -> None:
    """Runs one live rewind scenario end to end; fails the node when a step does not hold."""
    run = _LiveRewindRun(scenario, ledger)
    await run.live.run(label=f"RewindFiles LIVE {scenario.name}", system_prompt=scenario.agent_prompt, flow=run.flow)
