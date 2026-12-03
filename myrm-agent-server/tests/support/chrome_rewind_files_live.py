"""Two live model turns change one workspace file; rewinding the conversation with its files puts the file back to where each turn found it.

[INPUT]
- tests.support.chrome_live_agent_chat (POS: the agent, chat page, workspace and turns)
- tests.support.chrome_rewind_files_page (POS: the scripts that drive the Rewind dialog)
- tests.support.chrome_revert_live_page (POS: runs the scripts, hydrate script)
- tests.support.chrome_revert_live_turn (POS: waits for each model turn to end)

[OUTPUT]
- RewindFilesScenario: the two turns asked of the model and the file's text after each
- run_rewind_files_scenario(): agent, chat, two real model turns, rewind the second turn, reload, rewind the first, each through the dialog

[POS]
Shared by the node of tests/e2e/test_rewind_files_live_agent_chrome_e2e.py; the scenario is declared there, the flow lives here.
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

from tests.support.chrome_live_agent_chat import BASE_URL, LiveAgentChat, text_of, touch_progress  # noqa: E402
from tests.support.chrome_revert_live_page import HYDRATE_JS, evaluate, poll_until_ready  # noqa: E402
from tests.support.chrome_revert_live_turn import wait_turn_end  # noqa: E402
from tests.support.chrome_rewind_files_page import CONFIRM_JS, PREVIEW_JS, open_rewind_script, outcome_script  # noqa: E402
from tests.support.e2e_runtime_guard import E2EResourceLedger  # noqa: E402

_FILES_SCOPE = re.compile(r"Conversation and files|对话和文件")
_ONE_FILE_REVERTED = re.compile(r"1 file\(s\) were reverted|已回滚 1 个文件")
_REWOUND = re.compile(r"Conversation rewound|对话已回退")
_ADDED = re.compile(r"Added|新增")
_MODIFIED = re.compile(r"Modified|修改")
# The text the seed route writes next to the files of the turns; no rewind may touch it.
_SEED_TEXT = "line_a\nline_b\nline_c\n"


@dataclass(frozen=True)
class RewindFilesScenario:
    """One live node: the two turns the model is asked to do on one file and what the file holds after each."""

    name: str
    filename: str
    agent_prompt: str
    first_prompt: str
    first_token: str
    first_calls: int
    second_prompt: str
    second_token: str
    second_calls: int
    # The file's text (the model's trailing newline does not count) after the first turn, and after the second.
    after_first: str
    after_second: str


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
        self.live = LiveAgentChat(f"rewind_{scenario.name}", ledger)

    async def rewind(
        self, chat: McpChatSession, chat_id: str, *, user_index: int, operation: re.Pattern[str], restored_token: str
    ) -> None:
        """Rewinds to the user message at ``user_index`` as a user does: open the dialog, read what it says it will revert, confirm.

        The dialog's default scope is conversation and files, so the file preview is what the user is shown before the file goes.
        The rewound message and all after it go: the chat keeps the ``user_index`` user messages before it.
        """
        scenario = self.scenario
        trace = self.live.trace
        opened = await evaluate(chat, open_rewind_script(user_index), intent=EvaluateIntent.AGENT_SUBMIT)
        assert opened.get("ready") is True, f"the Rewind dialog did not open for user message {user_index}: {opened}"

        preview = await poll_until_ready(chat, PREVIEW_JS, timeout_sec=45.0, what="the rewind dialog's file preview")
        trace("preview", json.dumps(preview, ensure_ascii=False)[:400])
        assert preview.get("empty") is not True, (
            f"the dialog says there is nothing to revert although the turn changed {scenario.filename}: {preview}"
        )
        rows = _strings(preview.get("rows"))
        assert len(rows) == 1 and scenario.filename in rows[0] and operation.search(rows[0]), (
            f"the preview must list {scenario.filename} once as {operation.pattern}: {preview}"
        )
        assert any(_FILES_SCOPE.search(scope) for scope in _strings(preview.get("scopes"))), (
            f"the files scope must be on by default: {preview}"
        )

        confirmed = await evaluate(chat, CONFIRM_JS, intent=EvaluateIntent.AGENT_SUBMIT)
        assert confirmed.get("clicked") is True, f"the dialog has no confirm button: {confirmed}"
        outcome = await evaluate(chat, outcome_script(user_index), intent=EvaluateIntent.AGENT_SUBMIT)
        trace("outcome", json.dumps(outcome, ensure_ascii=False)[:500])
        assert outcome.get("ready") is True, (
            f"the rewind did not close the dialog and cut the chat to {user_index} user message(s): {outcome}"
        )
        toasts = " | ".join(_strings(outcome.get("toasts")))
        assert _REWOUND.search(toasts) and _ONE_FILE_REVERTED.search(toasts), (
            f"the toasts must report the rewind and one reverted file: {toasts!r}"
        )
        assert restored_token in str(outcome.get("composer")), f"the composer must hold the rewound message: {outcome}"
        stored_users = chat_user_message_count(chat_id, api_url=self.live.api_base)
        assert stored_users == user_index, (
            f"the server must hold only the {user_index} user message(s) before the rewound one, holds {stored_users}"
        )

    async def reload(self, chat: McpChatSession, chat_id: str) -> None:
        """Reloads the page: from here the chat shows its stored rows, whose assistant ids are not the ones the stream used."""
        touch_progress("rewind_live_reload")
        await chat.navigate_to_chat(chat_id, BASE_URL, timeout_sec=120.0)
        hydrated = await poll_until_ready(chat, HYDRATE_JS, timeout_sec=60.0, what="the stored messages after the reload")
        self.live.trace("reloaded", json.dumps(hydrated, ensure_ascii=False)[:300])
        assert hydrated.get("isRPrefix") is True, f"requestMessageId must be an r- prefixed request id after reload: {hydrated}"

    async def flow(self, chat: McpChatSession) -> None:
        scenario = self.scenario
        live = self.live
        live.trace("flow_start")
        chat_id, seed_path = await live.open_chat(chat)
        file_path = seed_path.parent / scenario.filename
        assert not file_path.exists(), f"the file of the turns must not exist before them: {file_path}"

        chat_id = await live.send_first_turn(chat, scenario.first_prompt, chat_id)
        first = await wait_turn_end(
            chat,
            chat_id,
            api_url=live.api_base,
            done_token=scenario.first_token,
            file_tool_calls=scenario.first_calls,
            trace=live.trace,
        )
        _assert_text(file_path, scenario.after_first, "after the first turn")
        live.trace("first_turn_done", f"calls={first.file_tool_calls}")

        await live.send_next_turn(chat, scenario.second_prompt, chat_id)
        second = await wait_turn_end(
            chat,
            chat_id,
            api_url=live.api_base,
            done_token=scenario.second_token,
            file_tool_calls=scenario.first_calls + scenario.second_calls,
            calls_before=first.file_tool_calls,
            trace=live.trace,
        )
        _assert_text(file_path, scenario.after_second, "after the second turn")
        live.trace("second_turn_done", f"calls={second.file_tool_calls}")

        await self.rewind(chat, chat_id, user_index=1, operation=_MODIFIED, restored_token=scenario.second_token)
        _assert_text(file_path, scenario.after_first, "after rewinding the second turn")
        live.trace("second_turn_rewound")

        await self.reload(chat, chat_id)
        await self.rewind(chat, chat_id, user_index=0, operation=_ADDED, restored_token=scenario.first_token)
        assert not file_path.exists(), (
            f"rewinding the first turn must remove the file it created: {file_path} content={text_of(file_path)!r}"
        )
        assert text_of(seed_path) == _SEED_TEXT, (
            f"a rewind must not touch a file the turns did not change: {text_of(seed_path)!r}"
        )
        live.trace("first_turn_rewound")
        live.ledger.register("chat", chat_id)


async def run_rewind_files_scenario(scenario: RewindFilesScenario, ledger: E2EResourceLedger) -> None:
    """Runs one live rewind scenario end to end; fails the node when a step does not hold."""
    run = _LiveRewindRun(scenario, ledger)
    await run.live.run(label=f"RewindFiles LIVE {scenario.name}", system_prompt=scenario.agent_prompt, flow=run.flow)
