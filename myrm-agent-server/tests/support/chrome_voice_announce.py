"""The page probes of the voice background announcement Chrome E2E: scripts the test runs in the WebUI and the wait on them.

[INPUT]
- tests.support.chrome_mcp_e2e (POS: page handles and script evaluation)

[OUTPUT]
- VOICE_BG_DONE_LISTENER_JS, VOICE_BG_DONE_PROBE_JS_TEMPLATE: record the `voice-bg-done` events the page dispatches and tell when a chat's expected headlines were announced
- TOAST_RECORDER_JS, TOASTS_SHOWN_JS_TEMPLATE: record the toasts that appear and tell when every expected [headline, level] pair has one
- SYSTEM_NOTIFICATION_LISTENER_JS, PAGE_DIAGNOSTIC_JS: record the system notifications and report what the page knows of the stream
- PIN_API_BASE_JS_TEMPLATE, SSE_BRIDGE_INSTALL_JS_TEMPLATE: point the page at the test backend and forward its real SSE frames to the page
- CHAT_MESSAGE_VISIBLE_JS_TEMPLATE: tell when the chat shows every expected text
- poll_until_ready: the last state a probe reported, once it says `ready` or the time is over

[POS]
Used by tests/e2e/test_voice_background_done_announce_chrome_e2e.py, which holds the scenario and its assertions.
"""

from __future__ import annotations

import time

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage

VOICE_BG_DONE_LISTENER_JS = """(() => {
  window.__myrmVoiceBgDone = [];
  window.addEventListener('voice-bg-done', (event) => {
    window.__myrmVoiceBgDone.push({
      title: event.detail?.title ?? null,
      message: event.detail?.message ?? null,
      chat_id: event.detail?.chat_id ?? null,
      at: Date.now(),
    });
  });
  return { armed: true };
})()"""

# The announcements of one chat, ready once every expected headline has been announced.
VOICE_BG_DONE_PROBE_JS_TEMPLATE = """(() => {
  const events = (window.__myrmVoiceBgDone || []).filter((event) => event.chat_id === '{chat_id}');
  const expected = {expected};
  return {
    ready: expected.every((headline) => events.some((event) => (event.title || '').includes(headline))),
    events,
  };
})()"""

# Every toast that appears, kept as the element so its text is read when asked; sonner marks the level it is styled by as
# `data-type`.
TOAST_RECORDER_JS = """(() => {
  window.__myrmToastEls = [];
  const note = (node) => {
    if (!(node instanceof Element)) return;
    node.querySelectorAll('[data-sonner-toast]').forEach(note);
    if (node.matches('[data-sonner-toast]') && !window.__myrmToastEls.includes(node)) window.__myrmToastEls.push(node);
  };
  new MutationObserver((records) => records.forEach((r) => r.addedNodes.forEach(note)))
    .observe(document.body, { childList: true, subtree: true });
  return { armed: true };
})()"""

# Ready once every expected [headline, level] pair has a toast of its own.
TOASTS_SHOWN_JS_TEMPLATE = """(() => {
  const toasts = (window.__myrmToastEls || []).map((el) => ({ level: el.getAttribute('data-type'), text: el.textContent || '' }));
  const expected = {expected};
  return { ready: expected.every(([headline, level]) => toasts.some((t) => t.level === level && t.text.includes(headline))), toasts };
})()"""

PAGE_DIAGNOSTIC_JS = """(() => {
  const resources = (performance.getEntriesByType('resource') || [])
    .map((r) => r.name)
    .filter((name) => name.includes('/notifications/stream'));
  return {
    href: window.location.href,
    hasChatBridge: typeof window.__MYRM_E2E_CHAT__?.attachToChat === 'function',
    apiBase: window.__MYRM_E2E_RUNTIME__?.apiBase
      ?? window.__MYRM_E2E_API_BASE__
      ?? null,
    leader: localStorage.getItem('myrm-sse-leader') ?? null,
    sseResources: resources,
    bridgeOpen: window.__myrmBridgeOpen === true,
    bridgeErrors: window.__myrmBridgeErrors || [],
    bridgeFrames: (window.__myrmBridgeFrames || []).slice(-3),
    bcMessages: (window.__myrmBcMessages || []).slice(-3),
    sysNotifications: (window.__myrmSystemNotifications || []).slice(-5),
    voiceBgDoneCount: (window.__myrmVoiceBgDone || []).length,
  };
})()"""

SYSTEM_NOTIFICATION_LISTENER_JS = """(() => {
  window.__myrmSystemNotifications = [];
  window.addEventListener('system-notification', (event) => {
    window.__myrmSystemNotifications.push({
      type: event.detail?.type ?? null,
      kind: event.detail?.data?.meta_data?.kind ?? null,
      at: Date.now(),
    });
  });
  return { armed: true };
})()"""

# Invisible same-origin iframe bridge: opens a real EventSource and forwards
# each SSE frame to BroadcastChannel so this page (when a follower) consumes
# the stream exactly like a leader tab broadcasting to followers.
# Warm-shell reuse may leave a previous test's bridge behind, so installing
# always tears down any prior EventSource/BroadcastChannel first.
PIN_API_BASE_JS_TEMPLATE = """(() => {
  const target = '{api_base}';
  let changed = false;
  if (window.__MYRM_E2E_API_BASE__ !== target) {
    window.__MYRM_E2E_API_BASE__ = target;
    changed = true;
  }
  if (
    window.__MYRM_E2E_RUNTIME__ &&
    typeof window.__MYRM_E2E_RUNTIME__ === 'object' &&
    window.__MYRM_E2E_RUNTIME__.apiBase !== target
  ) {
    window.__MYRM_E2E_RUNTIME__.apiBase = target;
    changed = true;
  }
  return {
    changed,
    apiBase: window.__MYRM_E2E_RUNTIME__?.apiBase ?? window.__MYRM_E2E_API_BASE__,
  };
})()"""

SSE_BRIDGE_INSTALL_JS_TEMPLATE = """(() => {
  window.__myrmBridgeFrames = [];
  window.__myrmBcMessages = [];
  window.__myrmBridgeErrors = [];
  window.__myrmBridgeOpen = false;
  window.__myrmSseBridgeInstalled = true;
  try {
    if (window.__myrmBridgeEs) {
      window.__myrmBridgeEs.close();
      window.__myrmBridgeEs = null;
    }
    if (window.__myrmBridgeBc) {
      window.__myrmBridgeBc.close();
      window.__myrmBridgeBc = null;
    }
    if (window.__myrmBridgePageBc) {
      window.__myrmBridgePageBc.close();
      window.__myrmBridgePageBc = null;
    }
  } catch (e) {
    window.__myrmBridgeErrors.push('teardown:' + String(e));
  }
  try {
    const frame = document.createElement('iframe');
    frame.style.display = 'none';
    frame.setAttribute('aria-hidden', 'true');
    document.body.appendChild(frame);
    const fw = frame.contentWindow;
    const bc = new fw.BroadcastChannel('myrm-sse-events');
    window.__myrmBridgeBc = bc;
    const es = new fw.EventSource('{sse_url}');
    window.__myrmBridgeEs = es;
    es.onopen = () => {
      window.__myrmBridgeOpen = true;
    };
    es.onmessage = (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        window.__myrmBridgeFrames.push({ type: payload.type, at: Date.now() });
        bc.postMessage({ kind: 'sse-event', payload });
      } catch (e) {
        window.__myrmBridgeErrors.push('parse:' + String(e));
      }
    };
    es.onerror = () => {
      window.__myrmBridgeErrors.push('es-error:' + es.readyState);
    };
    const pageBc = new fw.BroadcastChannel('myrm-sse-events');
    window.__myrmBridgePageBc = pageBc;
    pageBc.onmessage = (ev) => {
      window.__myrmBcMessages.push({ kind: ev.data?.kind, at: Date.now() });
    };
    return { installed: true };
  } catch (e) {
    return { installed: false, error: String(e) };
  }
})()"""

CHAT_MESSAGE_VISIBLE_JS_TEMPLATE = """(() => {
  const text = document.body?.innerText || '';
  const needles = {needles};
  return {
    ready: needles.every((needle) => text.includes(needle)),
    textSample: text.slice(0, 600),
  };
})()"""


def poll_until_ready(client: ChromeMcpClient, page: McpPage, expression: str, *, timeout_sec: float) -> dict[str, object]:
    """The last state ``expression`` reported on the page, once it says ``ready`` or ``timeout_sec`` is over.

    Not ``wait_for_state``: that may reload a page it takes for blank, and what this test watches lives in the page.
    """
    deadline = time.monotonic() + timeout_sec
    state: dict[str, object] = {}
    while time.monotonic() < deadline:
        evaluated = client.evaluate(page, expression, timeout_sec=10.0)
        if isinstance(evaluated, dict):
            state = evaluated
            if state.get("ready") is True:
                break
        time.sleep(0.5)
    return state
