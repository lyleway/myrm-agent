"""The approval card's edit view as a user works it: press Edit, read a field, rewrite it, press the confirm button.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: Chrome page handles, wait_for_state)

[OUTPUT]
- open_edit_view(): press the card's Edit button
- edit_view_fields(): every argument's field in the edit view: the kind of box it is and what it holds
- field_value(): what the edit view's field of one argument holds
- rewrite_field(): put a text in that field the way typing does and check that the page kept it
- confirm_edit(): press the button that runs the call with the arguments as the form holds them
- page_text(): everything a person at the page can read, the text each field holds included
- refusal(): the arguments the form marks as refused after a confirm, and the notice it shows
- edit_view_overflows(): what of the edit view sticks out of its dialog or the screen once its confirm button is scrolled into view

[POS]
Shared by the Chrome E2E files that edit what an approval card asks to run (tests/e2e/test_approval_edit_chrome_e2e.py,
test_approval_edit_nested_chrome_e2e.py, test_folder_grant_hidden_character_chrome_e2e.py). A field is found by its label,
which is the argument's name; a call with no other argument has the lone text area instead.
"""

from __future__ import annotations

import json
import time
from typing import cast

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


_PAGE_TEXT_JS = """(() => {
  const held = Array.from(document.querySelectorAll('input, textarea')).map((field) => field.value);
  return { ready: true, text: [document.body.innerText, ...held].join('\\n') };
})()"""

# A refused field wears the destructive border; the page's notice names the refused arguments.
_REFUSAL_JS = """(() => {
  const root = document.querySelector('[role="dialog"]') ?? document;
  const refused = Array.from(root.querySelectorAll('label.font-mono'))
    .filter((label) => label.parentElement?.querySelector('.border-destructive'))
    .map((label) => (label.textContent || '').trim());
  const notice = /(?:Parameter format error|参数格式错误)[:：]\\s*([^\\n]+)/.exec(document.body.innerText);
  return { ready: refused.length > 0 && notice !== null, refused, notice: notice ? notice[1].trim() : '' };
})()"""

# Scrolls the confirm button into view, as a person does to reach it, then reports what sticks out of the card's dialog or the
# screen: a field cut off by the dialog's edge is as unreadable as one past the screen's.
_LAYOUT_JS = """(() => {
  const root = document.querySelector('[role="dialog"]') ?? document;
  const confirm = Array.from(root.querySelectorAll('button')).find((node) => new RegExp(__CONFIRM__).test((node.textContent || '').trim()));
  const labels = Array.from(root.querySelectorAll('label.font-mono'));
  if (!confirm || labels.length === 0) return { ready: false };
  confirm.scrollIntoView({ block: 'center' });
  const width = window.innerWidth;
  const height = window.innerHeight;
  const frame = root === document ? { left: 0, right: width } : root.getBoundingClientRect();
  const left = Math.max(frame.left, 0);
  const right = Math.min(frame.right, width);
  const problems = [];
  const sideways = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - width;
  if (sideways > 0) problems.push('the page scrolls sideways by ' + sideways + 'px');
  for (const label of labels) {
    const box = label.parentElement?.querySelector('input, textarea')?.getBoundingClientRect();
    if (!box || box.left < left - 1 || box.right > right + 1) problems.push('the field of ' + label.textContent + ' spans ' + (box ? box.left + '..' + box.right : 'nothing') + ' of ' + left + '..' + right + 'px');
  }
  const reach = confirm.getBoundingClientRect();
  if (reach.left < left - 1 || reach.right > right + 1 || reach.top < 0 || reach.bottom > height) {
    problems.push('the confirm button sits at x ' + reach.left + '..' + reach.right + ', y ' + reach.top + '..' + reach.bottom + ' of x ' + left + '..' + right + ', y 0..' + height);
  }
  return { ready: true, problems };
})()""".replace("__CONFIRM__", json.dumps(_CONFIRM_BUTTON))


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
    fields = cast("list[dict[str, object]]", state["fields"])
    return {str(item["label"]): (str(item["tag"]), str(item["value"])) for item in fields}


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


def page_text(client: ChromeMcpClient, page: McpPage) -> str:
    """Everything a person at the page can read: its text and what every field holds."""
    return str(wait_for_state(client, page, _PAGE_TEXT_JS, timeout_sec=15.0)["text"])


def refusal(client: ChromeMcpClient, page: McpPage) -> tuple[list[str], str]:
    """The arguments the form marks as refused after a confirm, and the arguments its notice names."""
    state = wait_for_state(client, page, _REFUSAL_JS, timeout_sec=15.0)
    return cast("list[str]", state["refused"]), str(state["notice"])


def edit_view_overflows(client: ChromeMcpClient, page: McpPage) -> list[str]:
    """What of the edit view sticks out of its dialog or the screen once the confirm button is scrolled into view; empty when it all fits."""
    return cast("list[str]", wait_for_state(client, page, _LAYOUT_JS, timeout_sec=15.0)["problems"])
