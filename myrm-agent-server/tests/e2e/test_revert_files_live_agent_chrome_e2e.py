"""Chrome LIVE_AGENT E2E: a real model turn changes a workspace file, then after a page reload the chat's undo button restores it.

Three nodes, one UI scenario each; the flow they share lives in tests/support/chrome_revert_live.py:
1. The turn creates a file with file_write_tool: the undo removes it.
2. The turn creates a file and then edits it (two writes of one file): the undo removes it, not back to the draft; the badge and
   the popover name the file once.
3. The turn edits an existing file twice: the undo restores the text from before the turn, and the expanded review diff shows
   both edits.

Every node reloads the page before the undo: the stored assistant row keeps the request id (r- prefix) that the snapshots are
keyed by, and the undo button resolves the turn through it (requestMessageId || messageId).
"""

from __future__ import annotations

import pytest

from tests.support.chrome_live_agent_chat import FILE_STEPS_AGENT_PROMPT
from tests.support.chrome_revert_live import RevertLiveScenario, run_revert_live_scenario
from tests.support.e2e_runtime_guard import E2EResourceLedger

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600), pytest.mark.asyncio]

_CREATED = RevertLiveScenario(
    name="create",
    filename="created_e2e.txt",
    prompt=(
        "Use file_write_tool to create a new workspace file named created_e2e.txt "
        "whose content is exactly:\n"
        "CREATED_E2E_CONTENT_LINE_ONE\n"
        "CREATED_E2E_CONTENT_LINE_TWO\n"
        "The file does not exist yet. Do NOT read or inspect files first — just create "
        "created_e2e.txt with that content, then reply REVERT_LIVE_OK."
    ),
    agent_prompt=(
        "You create workspace files with file_write_tool. When the user asks you "
        "to create a file, call file_write_tool with the exact path and content — "
        "reading files is not required. Reply REVERT_LIVE_OK after the file is created."
    ),
    done_token="REVERT_LIVE_OK",
    before=None,
    after="CREATED_E2E_CONTENT_LINE_ONE\nCREATED_E2E_CONTENT_LINE_TWO\n",
    file_tool_calls=1,
)

_CREATED_THEN_EDITED = RevertLiveScenario(
    name="create_then_edit",
    filename="drafted_e2e.txt",
    prompt=(
        "Do these two steps in order, each with its own tool call, and do NOT read or inspect files at any point.\n"
        "1. Use file_write_tool to create a new workspace file named drafted_e2e.txt whose content is exactly:\n"
        "DRAFT_E2E_LINE\n"
        "2. Use file_edit_tool on drafted_e2e.txt to replace DRAFT_E2E_LINE with FINAL_E2E_LINE.\n"
        "When both tool calls have succeeded, reply REVERT_DRAFT_OK."
    ),
    agent_prompt=FILE_STEPS_AGENT_PROMPT,
    done_token="REVERT_DRAFT_OK",
    before=None,
    after="FINAL_E2E_LINE\n",
    file_tool_calls=2,
)

# batch_edit_e2e.txt is the file the seed route writes into the chat's workspace before the turn.
_EDITED_TWICE = RevertLiveScenario(
    name="edit_twice",
    filename="batch_edit_e2e.txt",
    prompt=(
        "The workspace file batch_edit_e2e.txt holds the lines line_a, line_b and line_c. "
        "Do these three steps in order, each with its own tool call (the edit tool refuses a file that was not read before):\n"
        "1. Use file_read_tool to read batch_edit_e2e.txt.\n"
        "2. Use file_edit_tool on batch_edit_e2e.txt to replace line_a with EDIT_ONE_E2E.\n"
        "3. Use file_edit_tool on batch_edit_e2e.txt to replace line_b with EDIT_TWO_E2E.\n"
        "When all three calls have succeeded, reply REVERT_TWICE_OK."
    ),
    agent_prompt=FILE_STEPS_AGENT_PROMPT,
    done_token="REVERT_TWICE_OK",
    before="line_a\nline_b\nline_c\n",
    after="EDIT_ONE_E2E\nEDIT_TWO_E2E\nline_c\n",
    file_tool_calls=2,
    diff_lines=("EDIT_ONE_E2E", "EDIT_TWO_E2E"),
)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_revert_files_live_agent_after_reload_restores_file(e2e_resource_ledger: E2EResourceLedger) -> None:
    await run_revert_live_scenario(_CREATED, e2e_resource_ledger)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_revert_files_live_agent_created_then_edited_file_is_removed(e2e_resource_ledger: E2EResourceLedger) -> None:
    await run_revert_live_scenario(_CREATED_THEN_EDITED, e2e_resource_ledger)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_revert_files_live_agent_file_edited_twice_returns_to_pre_turn_text(e2e_resource_ledger: E2EResourceLedger) -> None:
    await run_revert_live_scenario(_EDITED_TWICE, e2e_resource_ledger)
