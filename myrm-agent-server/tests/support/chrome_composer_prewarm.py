"""The chat composer's focus as a user gives and takes it, and the prewarm requests the page sends because of it.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: CDP page helpers)

[OUTPUT]
- focus_composer(): put the caret in the composer the way a press does, which makes the page warm the turn up
- leave_composer(): move focus out of the composer, which makes the page cancel that warm-up
- prewarm_requests(): the warm-up requests the page has sent since the first call, oldest first, each as ``<METHOD> <path> @<sent ms> answered@<ms> <status>``

[POS]
The page asks the server to warm a turn up when the composer gains focus, and asks it to cancel the warm-up a moment after focus
moved to something outside the composer. The server's warm-up builds the agent, starting its MCP servers on the way, so a test
of what a cancelled build leaves behind drives focus here and reads the processes the build started. The E2E harness keeps its
tabs out of the foreground and never steals focus, and a tab that is not the focused one gets no focus events from the browser:
the composer then receives the same ``focusin`` / ``focusout`` events a focused tab would have raised.
"""

from __future__ import annotations

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage

# A press marks the composer as engaged before it takes focus, and only an engaged composer cancels its warm-up when it loses focus.
_FOCUS_JS = """(() => {
  const input = document.querySelector('[data-chat-input]');
  if (!input) return { ok: false, err: 'input-not-found' };
  input.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
  let native = false;
  const seen = () => { native = true; };
  input.addEventListener('focusin', seen, { once: true });
  input.focus();
  input.removeEventListener('focusin', seen);
  if (!native) input.dispatchEvent(new FocusEvent('focusin', { bubbles: true }));
  return { ok: document.activeElement === input, native };
})()"""

_LEAVE_JS = """(() => {
  const input = document.querySelector('[data-chat-input]');
  if (!input) return { ok: false, err: 'input-not-found' };
  input.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));
  let native = false;
  const seen = () => { native = true; };
  input.addEventListener('focusout', seen, { once: true });
  const holder = document.activeElement;
  (holder instanceof HTMLElement && holder !== document.body ? holder : input).blur();
  input.removeEventListener('focusout', seen);
  if (!native) input.dispatchEvent(new FocusEvent('focusout', { bubbles: true }));
  return { ok: !document.activeElement?.closest('[data-chat-composer]'), native };
})()"""

# Records the page's own warm-up requests from the first call on: the resource timeline knows no method, and a cancel is a
# DELETE of the same path a start POSTs to.
_PREWARM_REQUESTS_JS = """(() => {
  if (!window.__prewarmSpy) {
    window.__prewarmSpy = [];
    const realFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = String(input && input.url ? input.url : input);
      if (!/\\/agents\\/chats\\/[^/?]+\\/prewarm/.test(url)) return realFetch(input, init);
      const method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
      const call = { method, path: url.replace(/^.*\\/api\\/v1/, ''), at: Math.round(performance.now()), done: null, status: 'pending' };
      window.__prewarmSpy.push(call);
      try {
        const response = await realFetch(input, init);
        call.status = response.status;
        call.done = Math.round(performance.now());
        return response;
      } catch (error) {
        call.status = String(error);
        throw error;
      }
    };
  }
  return window.__prewarmSpy.map((call) => `${call.method} ${call.path} @${call.at}ms answered@${call.done ?? 'never'}ms ${call.status}`);
})()"""


def focus_composer(client: ChromeMcpClient, page: McpPage) -> bool:
    """The composer takes focus, as after a press on it: the page warms the turn up.

    Returns whether the browser itself raised the focus event (otherwise it was dispatched).
    """
    focused = client.evaluate(page, _FOCUS_JS, timeout_sec=15.0)
    assert isinstance(focused, dict) and focused.get("ok") is True, f"the composer did not take focus: {focused}"
    return focused.get("native") is True


def leave_composer(client: ChromeMcpClient, page: McpPage) -> bool:
    """Focus leaves the composer for nothing inside it: the page cancels the warm-up once its short settle time is over.

    A composer that never took focus (the page warmed the chat up as it opened) has its leaving announced all the same, as
    for a user who pressed into it earlier. Returns whether the browser itself raised the focus event (otherwise it was
    dispatched).
    """
    left = client.evaluate(page, _LEAVE_JS, timeout_sec=15.0)
    assert isinstance(left, dict) and left.get("ok") is True, f"focus did not leave the composer: {left}"
    return left.get("native") is True


def prewarm_requests(client: ChromeMcpClient, page: McpPage) -> list[str]:
    """The warm-up requests the page has sent since this was first called, oldest first.

    The first call installs the recorder, so call it before the focus that should be recorded.
    """
    requests = client.evaluate(page, _PREWARM_REQUESTS_JS, timeout_sec=15.0)
    assert isinstance(requests, list), f"the page listed no requests: {requests!r}"
    return [str(request) for request in requests]
