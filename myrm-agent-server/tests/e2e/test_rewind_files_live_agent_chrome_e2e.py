"""Chrome LIVE_AGENT E2E: rewinding a real conversation with its files puts the workspace file back to where each turn found it.

One UI scenario, the flow lives in tests/support/chrome_rewind_files_live.py:
1. Turn one makes the model create a file with three lines; turn two makes it edit two of them in two separate calls.
2. The user rewinds to the second message through the dialog (default scope: conversation and files): the preview names the
   file once, and the file is back to the three lines of turn one, not to a half-edited text.
3. After a page reload the user rewinds to the first message: the preview names the file again (the page now shows the stored
   rows), and the file the first turn created is gone while the seeded file beside it stays as it was.
"""

from __future__ import annotations

import pytest

from tests.support.chrome_live_agent_chat import FILE_STEPS_AGENT_PROMPT
from tests.support.chrome_rewind_files_live import RewindFilesScenario, run_rewind_files_scenario
from tests.support.e2e_runtime_guard import E2EResourceLedger

pytestmark = [pytest.mark.integration, pytest.mark.timeout(600), pytest.mark.asyncio]

_TWO_TURNS = RewindFilesScenario(
    name="two_turns",
    filename="rewind_e2e.txt",
    agent_prompt=FILE_STEPS_AGENT_PROMPT,
    first_prompt=(
        "Use file_write_tool to create a new workspace file named rewind_e2e.txt whose content is exactly:\n"
        "ALPHA_ONE\n"
        "BETA_ONE\n"
        "GAMMA_ONE\n"
        "The file does not exist yet. Do NOT read or inspect files at any point. When the call has succeeded, reply REWIND_FIRST_OK."
    ),
    first_token="REWIND_FIRST_OK",
    first_calls=1,
    second_prompt=(
        "The workspace file rewind_e2e.txt holds the lines ALPHA_ONE, BETA_ONE and GAMMA_ONE. "
        "Make two separate file_edit_tool calls on it, in this order, and do NOT read or inspect files at any point:\n"
        "1. replace ALPHA_ONE with ALPHA_TWO\n"
        "2. replace BETA_ONE with BETA_TWO\n"
        "When both calls have succeeded, reply REWIND_SECOND_OK."
    ),
    second_token="REWIND_SECOND_OK",
    second_calls=2,
    after_first="ALPHA_ONE\nBETA_ONE\nGAMMA_ONE\n",
    after_second="ALPHA_TWO\nBETA_TWO\nGAMMA_ONE\n",
)


@pytest.mark.chrome_e2e(execution_mode="PRIVATE", access_scope="NAMESPACE_WRITE", workload="LIVE", private_reason="live_shpoib")
async def test_rewind_files_live_agent_two_turns_restore_the_file_step_by_step(e2e_resource_ledger: E2EResourceLedger) -> None:
    await run_rewind_files_scenario(_TWO_TURNS, e2e_resource_ledger)
