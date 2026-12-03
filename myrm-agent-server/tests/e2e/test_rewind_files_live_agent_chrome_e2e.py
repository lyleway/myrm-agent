"""Chrome LIVE_AGENT E2E: rewinding a real conversation with its files puts the workspace files back to where the turn found them.

Two UI scenarios, the flow lives in tests/support/chrome_rewind_files_live.py:
1. One model turn creates a file with file_write_tool and edits the seeded file with file_edit_tool.
2. The same on an agent that asks before every file change: the user presses Approve on each card, so the turn runs in one run per
   approval under one message id and each file change is made by a different run.
Then, in both:
3. The page is reloaded, so the chat shows its stored rows (their assistant ids are database ids, not the ones the stream used).
4. The user rewinds to the first message through the dialog (default scope: conversation and files): the preview names both files,
   the created one as added and the edited one as modified; after the confirm the created file is gone, the edited file holds its
   text from before the turn again, the toasts report two reverted files and the composer holds the rewound message.
"""

from __future__ import annotations

import pytest

from tests.support.chrome_live_agent_chat import FILE_STEPS_AGENT_PROMPT
from tests.support.chrome_rewind_files_live import RewindFilesScenario, run_rewind_files_scenario
from tests.support.e2e_runtime_guard import E2EResourceLedger

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600), pytest.mark.asyncio]

# batch_edit_e2e.txt is the file the seed route writes into the chat's workspace before the turn.
_ONE_TURN_TWO_FILES = RewindFilesScenario(
    name="one_turn_two_files",
    agent_prompt=FILE_STEPS_AGENT_PROMPT,
    prompt=(
        "The workspace file batch_edit_e2e.txt holds the lines line_a, line_b and line_c. "
        "Do these three steps in order, each with its own tool call (the edit tool refuses a file that was not read before):\n"
        "1. Use file_read_tool to read batch_edit_e2e.txt.\n"
        "2. Use file_write_tool to create a new workspace file named rewind_e2e.txt whose content is exactly:\n"
        "REWIND_E2E_LINE\n"
        "3. Use file_edit_tool on batch_edit_e2e.txt to replace line_b with REWIND_EDIT_E2E.\n"
        "When all three tool calls have succeeded, reply REWIND_FILES_OK."
    ),
    done_token="REWIND_FILES_OK",
    file_tool_calls=2,
    created_filename="rewind_e2e.txt",
    created_text="REWIND_E2E_LINE\n",
    edited_text="line_a\nREWIND_EDIT_E2E\nline_c\n",
)

# The edit is made by the run the first Approve resumes and the new file by the run the second Approve resumes.
_TWO_FILES_APPROVED = RewindFilesScenario(
    name="two_files_approved",
    agent_prompt=FILE_STEPS_AGENT_PROMPT,
    prompt=(
        "The workspace file batch_edit_e2e.txt holds the lines line_a, line_b and line_c. "
        "Do these three steps in order, each with its own tool call, and start a step only after the one before it has succeeded "
        "(the edit tool refuses a file that was not read before):\n"
        "1. Use file_read_tool to read batch_edit_e2e.txt.\n"
        "2. Use file_edit_tool on batch_edit_e2e.txt to replace line_b with APPROVED_EDIT_E2E.\n"
        "3. Use file_write_tool to create a new workspace file named approved_e2e.txt whose content is exactly:\n"
        "APPROVED_E2E_LINE\n"
        "When all three tool calls have succeeded, reply APPROVED_FILES_OK."
    ),
    done_token="APPROVED_FILES_OK",
    file_tool_calls=2,
    created_filename="approved_e2e.txt",
    created_text="APPROVED_E2E_LINE\n",
    edited_text="line_a\nAPPROVED_EDIT_E2E\nline_c\n",
    approval=True,
)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_rewind_files_live_agent_after_reload_reverts_the_files_of_the_turn(e2e_resource_ledger: E2EResourceLedger) -> None:
    await run_rewind_files_scenario(_ONE_TURN_TWO_FILES, e2e_resource_ledger)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_rewind_files_live_agent_after_approvals_reverts_the_files_of_both_runs(
    e2e_resource_ledger: E2EResourceLedger,
) -> None:
    await run_rewind_files_scenario(_TWO_FILES_APPROVED, e2e_resource_ledger)
