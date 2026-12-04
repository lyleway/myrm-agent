"""Real-model check that a file a command writes under a name that only contains a sandbox name reaches the artifact cards.

[INPUT]
- POST /api/v1/agents/agent-stream with the LITE model (POS: the whole server path, a real provider call, the real bash tool and local executor, SSE back)
- The ``artifacts`` event that ends the turn (POS: what the page draws its artifact cards from)

[OUTPUT]
- Fails when the command did not write its four files, when a file under a name of its own is missing from the event, or when ``run.py``, the name
  the sandbox writes its own entry point under, is in it.

[POS]
The executor scans the workspace for the files a command wrote, and the artifact processor behind it hides the sandbox's own files by name. Both read
one rule: a pattern names a whole file, so ``autorun.py`` and ``video_metadata.json`` are the user's output and ``run.py`` is not. A scanner that
matched a pattern anywhere in a name dropped the first two before the processor saw them.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping, Sequence

import pytest
from fastapi.testclient import TestClient

from tests.api.agent.utils import check_e2e_errors, get_lite_model_selection
from tests.support.real_model_workspace_turns import (
    TURN_TIMEOUT_SECONDS,
    harness_workspace,
    new_chat,
    perform_agent_stream,
    tool_message_texts,
)

pytestmark = [
    pytest.mark.usefixtures("stuck_turn_report"),
    pytest.mark.e2e,
    pytest.mark.skipif(not os.environ.get("LITE_API_KEY"), reason="E2E test requires LITE_API_KEY"),
    pytest.mark.timeout(TURN_TIMEOUT_SECONDS, method="thread"),
]

_USER_FILES = {"autorun.py", "video_metadata.json", "summary.csv"}
_SANDBOX_FILE = "run.py"
_COMMAND = f"python3 -c \"[open(name, 'w').write('x = 1') for name in {(*sorted(_USER_FILES), _SANDBOX_FILE)!r}]\""
_PROMPT = (
    "Use bash_code_execute_tool exactly once to run this command. Copy it exactly:\n"
    "{command}\n"
    "Then answer with the single word DONE."
)


def _card_filenames(events: Sequence[Mapping[str, object]]) -> set[str]:
    names: set[str] = set()
    for event in events:
        cards = event.get("data")
        if event.get("type") == "artifacts" and isinstance(cards, list):
            names.update(str(card["filename"]) for card in cards if isinstance(card, dict))
    return names


def test_a_user_file_that_contains_a_sandbox_name_reaches_the_artifact_cards(
    client: TestClient, sent: list[list[dict[str, object]]]
) -> None:
    chat_id = new_chat(client)

    answer, events, tool_calls = perform_agent_stream(
        client, _PROMPT.format(command=_COMMAND), chat_id, model_selection=get_lite_model_selection()
    )
    check_e2e_errors(events)

    assert tool_message_texts(sent), "the model never called the bash tool"
    workspace = asyncio.run(harness_workspace(chat_id))
    written = {name for name in (*_USER_FILES, _SANDBOX_FILE) if (workspace / name).is_file()}
    assert written == {*_USER_FILES, _SANDBOX_FILE}, f"the command did not write its files: {sorted(written)}"

    cards = _card_filenames(events)
    assert _USER_FILES <= cards, sorted(cards)
    assert _SANDBOX_FILE not in cards
    print(f"E2E_ARTIFACT_CARDS: chat={chat_id} tool_calls={tool_calls} cards={sorted(cards)} answer_end={answer.strip()[-40:]!r}")
