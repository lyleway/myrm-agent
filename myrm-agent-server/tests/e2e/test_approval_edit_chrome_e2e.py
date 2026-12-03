"""Chrome LIVE E2E: the command a user rewrites on the approval card runs in place of the call the model made.

Real business flow, no mocks and no API shortcut for the decision:

    user sends a message -> live model calls the bash tool -> the run parks behind the approval card
    -> user presses Edit, rewrites the command in the card's field and presses the confirm button
    -> the page sends an edit decision with the rewritten arguments -> the tool runs those, not the call the model made
    -> the skill's hooks, which see every bash call before and after it runs, recorded the rewritten command first, with its output.

Formal run::

    ./myrm-dev test -m chrome_e2e \\
      myrm-agent/myrm-agent-server/tests/e2e/test_approval_edit_chrome_e2e.py::<test_name>
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tests.support.chrome_approval_turn import APPROVAL_PROBE_URL, SHORT_ANSWER, bash_request, run_one_turn
from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, get_e2e_api_url, wait_for_state
from tests.support.chrome_skill_hooks_approval import (
    approve_cards_until_reply,
    describe_unanswered_resume,
    wait_for_approval_card,
)
from tests.support.chrome_skill_hooks_live_e2e import BASH_TOOL, COMMAND_OUTPUT, DONE_TOKEN, SkillChat, recording_hooks
from tests.support.chrome_skill_hooks_observe import wait_for_file
from tests.support.e2e_runtime_guard import E2EResourceLedger

_REWRITTEN_COMMAND = f"echo {COMMAND_OUTPUT}"
_EDIT_BUTTON = "^(Edit|编辑)$"
_CONFIRM_BUTTON = "^(Execute with Changes|以修改后参数执行)$"

# The card gives the command one text area when the call has nothing else to edit, and one input per argument otherwise.
_FIND_FIELD_JS = """(() => {
  const root = document.querySelector('[role="dialog"]') ?? document;
  const area = root.querySelector('textarea');
  if (area) return area;
  const label = Array.from(root.querySelectorAll('label')).find((node) => (node.textContent || '').trim() === 'command');
  return label?.parentElement?.querySelector('input') ?? null;
})()"""

_READ_FIELD_JS = f"""(() => {{
  const field = {_FIND_FIELD_JS};
  return {{ ready: field !== null, value: field ? field.value : '' }};
}})()"""


def _write_field_js(text: str) -> str:
    # A controlled field takes a value only through the native setter and an input event, which is what typing sends.
    return f"""(() => {{
  const field = {_FIND_FIELD_JS};
  if (!field) return {{ ok: false, err: 'edit-field-not-found' }};
  const setter = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value').set;
  setter.call(field, {json.dumps(text)});
  field.dispatchEvent(new Event('input', {{ bubbles: true }}));
  return {{ ok: true }};
}})()"""


def _press_js(label_pattern: str) -> str:
    return f"""(() => {{
  const root = document.querySelector('[role="dialog"]') ?? document;
  const wanted = new RegExp({json.dumps(label_pattern)});
  const buttons = Array.from(root.querySelectorAll('button'));
  const button = buttons.find((node) => wanted.test((node.textContent || '').trim()));
  if (!button) return {{ ok: false, err: 'button-not-found', buttons: buttons.map((node) => (node.textContent || '').trim()) }};
  button.scrollIntoView({{ block: 'center' }});
  button.click();
  return {{ ok: true }};
}})()"""


def _act(client: ChromeMcpClient, page: McpPage, script: str) -> None:
    done = client.evaluate(page, script, timeout_sec=15.0)
    assert isinstance(done, dict) and done.get("ok") is True, done


@pytest.mark.chrome_e2e(
    execution_mode="PRIVATE",
    access_scope="NAMESPACE_WRITE",
    workload="LIVE",
    private_reason="live_shpoib",
)
@pytest.mark.e2e_search_policy("empty")
@pytest.mark.integration
@pytest.mark.timeout(600)
def test_a_command_rewritten_on_the_approval_card_is_the_one_that_runs(
    tmp_path: Path, e2e_resource_ledger: E2EResourceLedger
) -> None:
    def rewrite_then_confirm(client: ChromeMcpClient, page: McpPage, probe: SkillChat, _chat_url: str) -> None:
        wait_for_approval_card(client, page)
        _act(client, page, _press_js(_EDIT_BUTTON))
        shown = wait_for_state(client, page, _READ_FIELD_JS, timeout_sec=15.0)
        assert APPROVAL_PROBE_URL in str(shown["value"]), f"the edit field does not hold the command the model called: {shown}"
        _act(client, page, _write_field_js(_REWRITTEN_COMMAND))
        # The field is controlled: a value the page's state did not take is put back by the next render.
        time.sleep(0.5)
        kept = wait_for_state(client, page, _READ_FIELD_JS, timeout_sec=15.0)
        assert kept["value"] == _REWRITTEN_COMMAND, f"the page did not keep the rewritten command: {kept}"
        _act(client, page, _press_js(_CONFIRM_BUTTON))
        try:
            # The edit view has no Approve button, so the helper waits for the run to move on and approves a card it parks behind next.
            approve_cards_until_reply(client, page, probe, DONE_TOKEN, timeout_sec=240.0, tolerate_closing_note=True)
        except AssertionError as failure:
            pytest.fail(describe_unanswered_resume(failure, client, page, probe, log_offset=probe.log_offset))

    probe = run_one_turn(
        tmp_path, e2e_resource_ledger, "editcard", bash_request(SHORT_ANSWER), rewrite_then_confirm, hooks_for=recording_hooks
    )

    api_url = get_e2e_api_url()
    wait_for_file(probe.out / "post_tool_calls.log", api_url=api_url)
    calls = [json.loads(line) for line in (probe.out / "pre_tool_calls.log").read_text(encoding="utf-8").splitlines()]
    results = [json.loads(line) for line in (probe.out / "post_tool_calls.log").read_text(encoding="utf-8").splitlines()]
    print(
        f"E2E_BASH_CALLS: before={[call.get('tool_input') for call in calls]} after={[str(r.get('tool_output'))[:160] for r in results]}"
    )
    # The first bash call the hooks saw is the one the card parked, as the user rewrote it; a model that calls the tool again
    # afterwards only adds lines.
    assert calls[0].get("tool_name") == BASH_TOOL, calls[0]
    ran = json.dumps(calls[0].get("tool_input"))
    assert COMMAND_OUTPUT in ran and APPROVAL_PROBE_URL not in ran, (
        f"the first bash call is not the rewritten command: {calls[0]}"
    )
    assert COMMAND_OUTPUT in str(results[0].get("tool_output")), f"the rewritten command did not run: {results[0]}"
