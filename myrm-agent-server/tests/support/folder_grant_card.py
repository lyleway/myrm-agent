"""The folder grant of an approval card as the page shows it, and the scripted model that asks to read a file.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: shared real-Chrome MCP helpers: page handles, HTTP access to the backend, state waits)
- tests.support.chrome_skill_hooks_live_e2e (POS: the agent and empty chat a real turn of a Chrome LIVE E2E runs in)
- tests.support.e2e_runtime_guard (POS: LIVE Chrome E2E runtime guard, home of the resource ledger a chat is registered in)
- tests.support.scripted_openai_endpoint (POS: the localhost OpenAI-compatible endpoint a test scripts; ChatRequest is its input)
- tests.support.scripted_tool_call_model (POS: the scripted model of the approval-card nodes, one tool call per user message)

[OUTPUT]
- open_chat_for_reads(): the agent that reads files with the file read tool, and an empty chat for it
- read_card(): the folders the card of a read lists to grant, and the text of the whole card
- tick_the_grant(): tick "also grant folder access" on the card and wait until the page shows it ticked
- paths_of() / chat_roots(): the paths in a list of access roots as an API answered with it / the roots the stored chat holds
- model_that_reads() / read_the_path_named_in(): the scripted model that reads with the file read tool, and the call of a model
  that reads the file the user names between backticks
- what_the_read_returned() / the_call_the_tool_ran(): the text the file read tool handed the model, and the arguments of the call
  it answered (an approved edit replaces the call in the history), both as the model received them
- ANSWER_PREFIX / READ_REASON: how the scripted model starts its answer, and the ``reason`` of a scripted read

[POS]
Shared by the folder grant Chrome E2E files (tests/e2e/test_folder_grant_chrome_e2e.py,
test_folder_grant_hidden_character_chrome_e2e.py).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, http_json, wait_for_state
from tests.support.chrome_skill_hooks_live_e2e import SkillChat, setup_file_read_chat
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.scripted_openai_endpoint import ChatRequest
from tests.support.scripted_tool_call_model import ScriptedToolCallModel

READ_REASON = "Read the file you named."
ANSWER_PREFIX = "The file holds: "
_FILE_READ_TOOL = "file_read_tool"
_SYSTEM_PROMPT = (
    "You read files with the file read tool when the user asks. Call it once with exactly the path the user gives, keeping "
    "every character of it, spaces included, then reply with the secret token the file holds, on one line."
)

_GRANT_BOX = '[role="checkbox"][aria-labelledby$="-title"]'
# The folder grant of the card: whether it is ticked, the folders it lists and the text of the whole card, as the page shows them.
_CARD_JS = f"""(() => {{
  const box = document.querySelector('{_GRANT_BOX}');
  const panel = box ? box.closest('div.space-y-2') : null;
  const folders = panel ? Array.from(panel.querySelectorAll('li span.font-mono')).map((el) => el.textContent ?? '') : [];
  const text = panel?.parentElement?.innerText ?? '';
  return {{ ready: Boolean(box), checked: box?.getAttribute('aria-checked') === 'true', folders, text }};
}})()"""
_TICKED_JS = f"""(() => {{
  const box = document.querySelector('{_GRANT_BOX}');
  return {{ ready: box?.getAttribute('aria-checked') === 'true' }};
}})()"""
_TICK_JS = f"(() => {{ document.querySelector('{_GRANT_BOX}')?.click(); return true; }})()"


def open_chat_for_reads(tmp_path: Path, ledger: E2EResourceLedger) -> SkillChat:
    return setup_file_read_chat(tmp_path, ledger, "e2egrant", _SYSTEM_PROMPT)


def read_card(client: ChromeMcpClient, page: McpPage) -> dict[str, object]:
    card = client.evaluate(page, _CARD_JS, timeout_sec=15.0)
    assert isinstance(card, dict) and card.get("ready") is True, card
    return card


def tick_the_grant(client: ChromeMcpClient, page: McpPage) -> None:
    assert client.evaluate(page, _TICK_JS, timeout_sec=15.0) is True
    wait_for_state(client, page, _TICKED_JS, timeout_sec=30.0)


def paths_of(roots: object, response: object) -> list[str]:
    assert isinstance(roots, list), response
    return [str(root["path"]) for root in roots if isinstance(root, dict)]


def chat_roots(chat_id: str) -> list[str]:
    """The folders the stored chat holds; a chat that holds none stores null."""
    response = http_json("GET", f"{get_e2e_api_url()}/api/v1/chats/{chat_id}")
    data = response.get("data") if isinstance(response, dict) else None
    chat = data.get("chat") if isinstance(data, dict) else None
    assert isinstance(chat, dict) and "session_access_roots" in chat, response
    return paths_of(chat["session_access_roots"] or [], response)


def model_that_reads(call: dict[str, object] | Callable[[str], dict[str, object]]) -> ScriptedToolCallModel:
    """A model that reads with the file read tool, as ``call`` says, and then quotes what the tool returned."""
    return ScriptedToolCallModel(_FILE_READ_TOOL, call, answer=lambda tool_text: f"{ANSWER_PREFIX}{tool_text}")


def _request_with_the_tools_answer(model: ScriptedToolCallModel) -> ChatRequest:
    """The agent's last request to the model, the one that carries what the file read tool answered."""
    answered = [r for r in model.requests if _FILE_READ_TOOL in r.tool_names and r.last_tool_text is not None]
    assert answered, "the model was never given the tool's answer"
    return answered[-1]


def what_the_read_returned(model: ScriptedToolCallModel) -> str:
    """What the file read tool handed the model for the read it made: the file's text, or the tool's refusal naming the path."""
    returned = _request_with_the_tools_answer(model).last_tool_text
    assert returned is not None
    return returned


def the_call_the_tool_ran(model: ScriptedToolCallModel) -> dict[str, object]:
    """The arguments of the call the tool answered, as the history the model was given records it.

    The model made the call with its own arguments; a call the person edited on the card is in the history as edited.
    """
    for message in reversed(_request_with_the_tools_answer(model).messages):
        calls = message.get("tool_calls")
        if message.get("role") != "assistant" or not isinstance(calls, list) or not calls:
            continue
        function = calls[0].get("function") if isinstance(calls[0], dict) else None
        arguments = function.get("arguments") if isinstance(function, dict) else None
        assert isinstance(arguments, str), message
        ran = json.loads(arguments)
        assert isinstance(ran, dict), arguments
        return ran
    raise AssertionError("the history the model was given holds no tool call")


def read_the_path_named_in(asked: str) -> dict[str, object]:
    """The call of a model that reads the file the user names between backticks.

    The agent's notes arrive merged in front of the user's words and carry backticks of their own (the widget declaration's
    ``var(--widget-bg)``), so the file is the last text between backticks.
    """
    named = re.findall(r"`([^`]+)`", asked)
    assert named, f"the request names no file between backticks: {asked!r}"
    return {"paths": [named[-1]], "reason": READ_REASON}
