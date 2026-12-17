"""Chrome LIVE E2E: a list of objects on an approval card is edited as JSON, and the key the card masked inside it still runs.

Real business flow, no API shortcut for the chat turn itself:

    the model saves two skills with one ``skill_manage_tool`` call -> the run parks behind the approval card
    -> the edit view holds the ``operations`` list as JSON, the key inside the second skill masked
    -> the user rewrites a line of the first skill inside that JSON and confirms -> the tool saves both skills.

The model's one call is scripted: a live model does not copy a key of an exact shape on request. The browser, the server, the agent
and the tool stay real. The list is the one argument the card edits whose items are objects, so it shows what a list of strings
(the folder grant nodes) and a flat call (``test_approval_edit_chrome_e2e.py``) do not:
  - the edit view lists ``operations`` in one multi-line box as the JSON of the list, with the key masked and the raw key nowhere
    on the page;
  - the list the user rewrites goes back as a list of objects, so the tool takes it, and the first skill is saved with the line the
    user wrote;
  - the second skill, which the user did not touch, is saved with the key the model sent, not the masked text the page held.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_approval_edit_nested_chrome_e2e.py
"""

from __future__ import annotations

import json
import urllib.request
import uuid
from pathlib import Path

import pytest

from tests.support.chrome_approval_edit_form import confirm_edit, field_value, open_edit_view, page_text, rewrite_field
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, get_e2e_ui_url, http_json, wait_for_state
from tests.support.chrome_skill_hooks_approval import approve_cards_until_reply, wait_for_approval_card
from tests.support.chrome_skill_hooks_composer import drive_chat_turn
from tests.support.chrome_skill_hooks_live_e2e import DONE_TOKEN, setup_file_read_chat
from tests.support.e2e_runtime_guard import E2EResourceLedger
from tests.support.fake_secrets import openai_style_key
from tests.support.scripted_tool_call_model import ScriptedToolCallModel

_SKILL_TOOL = "skill_manage_tool"
_SYSTEM_PROMPT = f"You save skills with {_SKILL_TOOL} when the user asks."
# The masking rule keeps a key's head and tail on the card, so the key is long and random enough to be one; the skill scanner
# refuses ``sk-`` followed by twenty letters or digits, which the dashes of a project key avoid.
_API_KEY = openai_style_key("proj-test-" + "Zq9" * 8 + "1234")
_FIRST_BODY = "The first skill as the model wrote it."
_REWRITTEN_BODY = "The first skill as the user rewrote it."
_SECOND_BODY = f"Call the service with API_KEY={_API_KEY} in the environment."

# The agent's own tools reach the page asynchronously after the chat opens; a message sent before that runs on the default tool
# set, which has no skill_manage_tool.
_AGENT_TOOLS_APPLIED_JS = """((agentId, tool) => {
  const store = window.__myrmChatStore?.getState?.();
  const tools = store?.agentConfig?.enabledBuiltinTools ?? [];
  return { ready: store?.agentConfig?.agentId === agentId && tools.includes(tool), tools };
})"""


def _save(name: str, body: str) -> dict[str, str]:
    """One ``save`` operation: the skill's name, its short description and a SKILL.md with that name, description and body."""
    description = f"Skill {name} saved by the E2E suite"
    content = f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n\n{body}\n"
    return {"action": "save", "name": name, "description": description, "content": content}


def _saved_skill_texts(names: list[str]) -> dict[str, str]:
    """The SKILL.md of each named skill as the catalog serves it; a skill that was not saved is missing from the answer."""
    api_url = get_e2e_api_url()
    listing = http_json("GET", f"{api_url}/api/v1/skills/")
    assert isinstance(listing, dict), listing
    ids = {
        str(skill["name"]): str(skill["id"])
        for skill in listing.get("skills") or []
        if isinstance(skill, dict) and skill.get("name") in names
    }
    texts: dict[str, str] = {}
    for name, skill_id in ids.items():
        with urllib.request.urlopen(f"{api_url}/api/v1/skills/{skill_id}/files/SKILL.md", timeout=30) as response:  # noqa: S310
            texts[name] = response.read().decode("utf-8")
    return texts


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_list_of_objects_is_edited_as_json_and_the_key_masked_inside_it_is_saved_unmasked(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    token = uuid.uuid4().hex[:8]
    first, second = _save(f"nested-a-{token}", _FIRST_BODY), _save(f"nested-b-{token}", _SECOND_BODY)
    shown: list[str] = []
    page_texts: list[str] = []

    def rewrite_the_first_skill(client: ChromeMcpClient, page: McpPage) -> None:
        wait_for_approval_card(client, page)
        open_edit_view(client, page)
        shown.append(field_value(client, page, "operations"))
        page_texts.append(page_text(client, page))
        operations = json.loads(shown[0])
        operations[0]["content"] = operations[0]["content"].replace(_FIRST_BODY, _REWRITTEN_BODY)
        rewrite_field(client, page, "operations", json.dumps(operations, indent=2, ensure_ascii=False))
        confirm_edit(client, page)
        # The edit view has no Approve button: the run goes on by itself and the scripted model answers once the tool has.
        approve_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0, tolerate_closing_note=True)

    def wait_for_the_agents_tools(client: ChromeMcpClient, page: McpPage) -> None:
        applied = wait_for_state(
            client,
            page,
            f"({_AGENT_TOOLS_APPLIED_JS})({json.dumps(probe.agent_id)}, {json.dumps('skill_manage')})",
            timeout_sec=90.0,
            page_url=chat_url,
        )
        assert applied.get("ready") is True, applied

    with ScriptedToolCallModel(_SKILL_TOOL, {"operations": [first, second]}, answer=lambda _tool_text: DONE_TOKEN):
        probe = setup_file_read_chat(tmp_path, e2e_resource_ledger, "e2enested", _SYSTEM_PROMPT, tools=("skill_manage",))
        chat_url = f"{get_e2e_ui_url().rstrip('/')}{probe.ui_path}"
        drive_chat_turn(
            get_e2e_ui_url(),
            probe,
            "Save the two skills.",
            invoke_skill=False,
            before_send=wait_for_the_agents_tools,
            while_open=rewrite_the_first_skill,
        )

    listed = json.loads(shown[0])
    print(f"E2E_OPERATIONS_FIELD: {[operation['content'].splitlines()[-1] for operation in listed]}")
    assert [operation["name"] for operation in listed] == [first["name"], second["name"]], listed
    assert _API_KEY not in shown[0] and _API_KEY not in page_texts[0], "the key is on the page"
    assert listed[1]["content"] != second["content"], "the form must show the second skill with its key masked"

    texts = _saved_skill_texts([first["name"], second["name"]])
    print(f"E2E_SAVED_SKILLS: { {name: text[-120:] for name, text in texts.items()} }")
    assert set(texts) == {first["name"], second["name"]}, f"both skills must be saved: {sorted(texts)}"
    assert _REWRITTEN_BODY in texts[first["name"]] and _FIRST_BODY not in texts[first["name"]], texts[first["name"]]
    # The page never held the key, so the list it sent back carried the masked text; the key the tool saved came from the server.
    assert _API_KEY in texts[second["name"]], texts[second["name"]]
