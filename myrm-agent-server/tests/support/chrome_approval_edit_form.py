"""The approval card's edit view as a user works it: press Edit, read a field, rewrite it, press the confirm button.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: Chrome page handles, wait_for_state)

[OUTPUT]
- open_edit_view(): press the card's Edit button
- edit_view_fields(): every argument's field in the edit view: the kind of box it is and what it holds
- field_value(): what the edit view's field of one argument holds
- rewrite_field(): put a text in that field the way typing does and check that the page kept it
- confirm_edit(): press the button that runs the call with the arguments as the form holds them

[POS]
Shared by the Chrome E2E files that edit what an approval card asks to run (tests/e2e/test_approval_edit_chrome_e2e.py,
test_folder_grant_hidden_character_chrome_e2e.py). A field is found by its label, which is the argument's name; a call with no
other argument has the lone text area instead.
"""

from __future__ import annotations

import json
import time

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, wait_for_state

_EDIT_BUTTON = "^(Edit|编辑)$"
_CONFIRM_BUTTON = "^(Execute with Changes|以修改后参数执行)$"


def _find_field_js(label: str) -> str:
    return f"""(() => {{
  const root = document.querySelector('[role="dialog"]') ?? document;
  const named = Array.from(root.querySelectorAll('label')).find((node) => (node.textContent || '').trim() === {json.dumps(label)});
  return named?.parentElement?.querySelector('input, textarea') ?? root.querySelector('textarea');
}})()"""


def _read_field_js(label: str) -> str:
    return f"""(() => {{
  const field = {_find_field_js(label)};
  return {{ ready: field !== null, value: field ? field.value : '' }};
}})()"""


_LIST_FIELDS_JS = """(() => {
  const root = document.querySelector('[role="dialog"]') ?? document;
  const fields = Array.from(root.querySelectorAll('label.font-mono'))
    .map((label) => {
      const field = label.parentElement?.querySelector('input, textarea');
      return field ? { label: (label.textContent || '').trim(), tag: field.tagName.toLowerCase(), value: field.value } : null;
    })
    .filter((item) => item !== null);
  return { ready: fields.length > 0, fields };
})()"""


def _write_field_js(label: str, text: str) -> str:
    # A controlled field takes a value only through the native setter and an input event, which is what typing sends.
    return f"""(() => {{
  const field = {_find_field_js(label)};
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


def open_edit_view(client: ChromeMcpClient, page: McpPage) -> None:
    _act(client, page, _press_js(_EDIT_BUTTON))


def edit_view_fields(client: ChromeMcpClient, page: McpPage) -> dict[str, tuple[str, str]]:
    """Argument name -> (``input`` or ``textarea``, the text it holds) for every argument the edit view lists."""
    state = wait_for_state(client, page, _LIST_FIELDS_JS, timeout_sec=15.0)
    return {str(item["label"]): (str(item["tag"]), str(item["value"])) for item in state["fields"]}


def field_value(client: ChromeMcpClient, page: McpPage, label: str) -> str:
    return str(wait_for_state(client, page, _read_field_js(label), timeout_sec=15.0)["value"])


def rewrite_field(client: ChromeMcpClient, page: McpPage, label: str, text: str) -> None:
    _act(client, page, _write_field_js(label, text))
    # The field is controlled: a value the page's state did not take is put back by the next render.
    time.sleep(0.5)
    kept = field_value(client, page, label)
    assert kept == text, f"the page did not keep the rewritten {label}: {kept!r}"


def confirm_edit(client: ChromeMcpClient, page: McpPage) -> None:
    _act(client, page, _press_js(_CONFIRM_BUTTON))
