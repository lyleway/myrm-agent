"""What the credential-revocation Chrome E2E tests watch in a signed-in browser, and how they put the admin account back.

A signed-in browser holds an event stream and a terminal WebSocket open. The probes run on a page that is not the app: the app
signs itself out on the first refused request, and its runtime binding sends `/api/v1` and `/webui` calls straight to the backend,
whereas a plain document of the UI origin reaches the backend the way a user's browser does, through the UI server's forwarding
hop. Nothing on such a page reacts to the revocation, so the test reads how the server ended each connection, and when.

Everything the tests change on the admin account is put back by `restore_admin_account`: a persistent isolated runtime keeps its
admin between runs.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import cast

import httpx

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, guarded_httpx_request, navigate_mcp_page
from tests.support.webui_link_browser import PASSWORD, USERNAME, exchange_status, issue_token, page_origin, wait_for_app

STREAM_ENDED = "ended"
STREAM_FAILED = "error"
SOCKET_OPEN = "open"
SOCKET_CLOSED = "closed"
SESSION_STREAM = "sessionStreamProbe"
MACHINE_STREAM = "machineStreamProbe"
TERMINAL = "terminalProbe"
# What a revoked connection is told: the WebSocket close code the server picks for "credential revoked".
REVOKED_CLOSE_CODE = 4401
CONNECTION_WAIT_SEC = 10.0
_POLL_SEC = 0.25

# `__NAME__` is the window property the probe publishes itself under; `__CREDENTIALS__` is `include` for a request that carries
# the session cookie and `omit` for one that is only a machine's own loopback request. `no-store` keeps the browser from holding
# a probe back behind an identical request whose headers have not arrived yet (an event stream's come with its first byte):
# without it a second identical stream stayed `pending` and a cut it should have met went unseen.
_START_STREAM_PROBE_JS = """(() => {
  const startedAt = performance.now();
  const probe = { status: 'pending', httpStatus: null, contentType: null, bytes: 0, elapsedMs: null, error: null };
  const settle = (status) => {
    probe.status = status;
    probe.elapsedMs = Math.round(performance.now() - startedAt);
  };
  window.__NAME__ = probe;
  fetch('/api/v1/workspace/stream', { credentials: '__CREDENTIALS__', cache: 'no-store', headers: { Accept: 'text/event-stream' } })
    .then(async (response) => {
      probe.status = 'open';
      probe.httpStatus = response.status;
      probe.contentType = response.headers.get('content-type');
      const reader = response.body.getReader();
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        probe.bytes += value.length;
      }
      settle('ended');
    })
    .catch((error) => {
      probe.error = String(error);
      settle('error');
    });
  return { ready: true };
})()"""

# `__ID__` is the id of a terminal the session owns.
_START_TERMINAL_PROBE_JS = """(() => {
  const probe = { status: 'pending', frames: 0, closeCode: null, wasClean: null, reason: null };
  window.__NAME__ = probe;
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  const socket = new WebSocket(`${scheme}://${location.host}/api/v1/terminal/sessions/__ID__/stream`);
  socket.onopen = () => { probe.status = 'open'; };
  socket.onmessage = () => { probe.frames += 1; };
  socket.onclose = (event) => {
    probe.status = 'closed';
    probe.closeCode = event.code;
    probe.wasClean = event.wasClean;
    probe.reason = event.reason;
  };
  return { ready: true };
})()"""


# The app's own workspace stream (dev-build handles of `ConnectionManager`): connected, and how often the app had to reconnect it.
_WATCH_WORKSPACE_STREAM_JS = """(async () => {
  const wait = window.__MYRM_WAIT_WORKSPACE_STREAM__;
  if (typeof wait !== 'function') return { ok: false, err: 'missing-wait-hook' };
  const ready = await wait(30000);
  window.__workspaceStreamReconnects = 0;
  window.addEventListener('myrm_workspace_stream_reconnected', () => { window.__workspaceStreamReconnects += 1; });
  return ready;
})()"""

_WORKSPACE_STREAM_STATE_JS = """(() => ({
  connected: window.__MYRM_WORKSPACE_STREAM_STATUS__?.().connected ?? null,
  reconnects: window.__workspaceStreamReconnects ?? null,
}))()"""


def start_stream_probe(browser: ChromeMcpClient, page: McpPage, name: str, *, with_session: bool) -> None:
    """Open the workspace event stream on the page, as its session (or, without one, as the machine itself), and keep reading it."""
    script = _START_STREAM_PROBE_JS.replace("__NAME__", name).replace("__CREDENTIALS__", "include" if with_session else "omit")
    started = browser.evaluate(page, script, timeout_sec=15.0)
    assert isinstance(started, dict) and started.get("ready") is True, started


def start_terminal_probe(browser: ChromeMcpClient, page: McpPage, name: str, terminal_id: str) -> None:
    """Attach the page's session to a terminal it owns, over a WebSocket, and record what happens to the socket."""
    assert terminal_id.isalnum(), terminal_id
    script = _START_TERMINAL_PROBE_JS.replace("__NAME__", name).replace("__ID__", terminal_id)
    started = browser.evaluate(page, script, timeout_sec=15.0)
    assert isinstance(started, dict) and started.get("ready") is True, started


def read_probe(browser: ChromeMcpClient, page: McpPage, name: str) -> dict[str, object]:
    probe = browser.evaluate(page, f"(() => window.{name} ?? {{ status: 'missing' }})()", timeout_sec=15.0)
    assert isinstance(probe, dict) and probe.get("status") != "missing", f"no probe named {name} on the page: {probe}"
    return probe


def wait_for_probe(
    browser: ChromeMcpClient,
    page: McpPage,
    name: str,
    reached: Callable[[dict[str, object]], bool],
    *,
    timeout_sec: float,
    what: str,
) -> dict[str, object]:
    """The probe once `reached` accepts what it published; fails with the last reading when `what` does not happen in time."""
    deadline = time.monotonic() + timeout_sec
    while True:
        probe = read_probe(browser, page, name)
        if reached(probe):
            return probe
        assert time.monotonic() < deadline, f"{name}: {what} did not happen within {timeout_sec:.0f}s: {probe}"
        time.sleep(_POLL_SEC)


def request_json_from_page(
    browser: ChromeMcpClient, page: McpPage, method: str, path: str, body: Mapping[str, object] | None = None
) -> tuple[int, object]:
    """Send a JSON request as the open page does; returns the status and the parsed answer (`None` when it is not JSON)."""
    options: dict[str, object] = {"method": method, "credentials": "include", "headers": {"Content-Type": "application/json"}}
    if body is not None:
        options["body"] = json.dumps(dict(body))
    script = f"""(async () => {{
  const response = await fetch({json.dumps(path)}, {json.dumps(options)});
  const answer = await response.json().catch(() => null);
  return {{ status: response.status, answer }};
}})()"""
    result = browser.evaluate(page, script, timeout_sec=30.0)
    assert isinstance(result, dict) and isinstance(result.get("status"), int), result
    return int(str(result["status"])), result.get("answer")


def guarded_response(client: httpx.Client, method: str, url: str, **kwargs: object) -> httpx.Response:
    """`guarded_httpx_request` for an `httpx.Client`: what comes back is an `httpx.Response`."""
    return cast(httpx.Response, guarded_httpx_request(client, method, url, **kwargs))


def hold_connections(browser: ChromeMcpClient, page: McpPage, admin: httpx.Client, api_url: str) -> str:
    """Sign the browser in with a login link, then let it hold a terminal socket and the workspace event stream as that session.

    The page ends on a plain document of the UI origin, where the probes run. Returns the id of the terminal it opened.
    """
    origin = page_origin(browser, page)
    assert exchange_status(browser, page, origin, issue_token(admin, api_url)) == 200, "the login link was refused"
    wait_for_app(browser, page)
    navigate_mcp_page(browser, page, f"{origin}/api/v1/health")
    status, opened = request_json_from_page(browser, page, "POST", "/api/v1/terminal/sessions", {})
    assert status == 201 and isinstance(opened, dict), f"the terminal was not opened: {status} {opened}"
    terminal_id = str(opened["id"])
    try:
        start_terminal_probe(browser, page, TERMINAL, terminal_id)
        start_stream_probe(browser, page, SESSION_STREAM, with_session=True)
        wait_for_probe(
            browser,
            page,
            TERMINAL,
            lambda probe: probe["status"] == SOCKET_OPEN,
            timeout_sec=15.0,
            what="the terminal socket opening",
        )
    except BaseException:
        end_terminal(admin, api_url, PASSWORD, terminal_id)
        raise
    return terminal_id


def assert_connections_held(browser: ChromeMcpClient, page: McpPage, *, for_sec: float) -> None:
    """Nothing cut the session's terminal socket or its event stream during the last `for_sec` seconds."""
    time.sleep(for_sec)
    stream = read_probe(browser, page, SESSION_STREAM)
    assert stream["status"] in ("pending", "open") and stream["httpStatus"] in (None, 200), f"the event stream was cut: {stream}"
    terminal = read_probe(browser, page, TERMINAL)
    assert terminal["status"] == SOCKET_OPEN, f"the terminal socket was cut: {terminal}"


def wait_for_terminal_revoked(browser: ChromeMcpClient, page: McpPage) -> dict[str, object]:
    """The terminal socket closes with the revoked code, and cleanly."""
    closed = wait_for_probe(
        browser,
        page,
        TERMINAL,
        lambda probe: probe["status"] == SOCKET_CLOSED,
        timeout_sec=CONNECTION_WAIT_SEC,
        what="the terminal socket closing",
    )
    assert closed["closeCode"] == REVOKED_CLOSE_CODE and closed["wasClean"] is True, f"the terminal socket: {closed}"
    return closed


def wait_for_stream_ended(browser: ChromeMcpClient, page: McpPage, name: str) -> dict[str, object]:
    """The event stream ends the way a finished response does: an event stream answered 200, and no transport error."""
    ended = wait_for_probe(
        browser,
        page,
        name,
        lambda probe: probe["status"] in (STREAM_ENDED, STREAM_FAILED),
        timeout_sec=CONNECTION_WAIT_SEC,
        what="the event stream ending",
    )
    assert ended["status"] == STREAM_ENDED, f"{name} did not end cleanly: {ended}"
    assert ended["httpStatus"] == 200 and "text/event-stream" in str(ended["contentType"]), ended
    return ended


def watch_workspace_stream(browser: ChromeMcpClient, page: McpPage) -> None:
    """Wait until the app's own workspace stream is connected, then count the reconnections the app makes from here on."""
    ready = browser.evaluate(page, _WATCH_WORKSPACE_STREAM_JS, timeout_sec=45.0)
    assert isinstance(ready, dict) and ready.get("ok") is True, f"the app's workspace stream did not connect: {ready}"


def workspace_stream_state(browser: ChromeMcpClient, page: McpPage) -> tuple[object, object]:
    """Whether the app's workspace stream is connected, and how many times it reconnected since `watch_workspace_stream`."""
    state = browser.evaluate(page, _WORKSPACE_STREAM_STATE_JS, timeout_sec=15.0)
    assert isinstance(state, dict), state
    return state["connected"], state["reconnects"]


def end_terminal(client: httpx.Client, api_url: str, password: str, terminal_id: str) -> None:
    """End a terminal a test opened. It belongs to the admin's session user, so it is ended from a fresh session of that user."""
    with suppress(httpx.HTTPError):
        signed_in = guarded_response(
            client,
            "POST",
            f"{api_url}/webui/auth/login",
            json={"username": USERNAME, "password": password},
            timeout=30.0,
        )
        if signed_in.status_code == 200:
            guarded_httpx_request(client, "DELETE", f"{api_url}/api/v1/terminal/sessions/{terminal_id}", timeout=30.0)


def restore_admin_account(client: httpx.Client, api_url: str, password: str) -> None:
    """Put the admin password and the "require password" switch back to what the next run starts from.

    Each step is tried on its own: one that fails must not leave the other undone.
    """
    if password != PASSWORD:
        with suppress(httpx.HTTPError):
            guarded_httpx_request(
                client,
                "POST",
                f"{api_url}/webui/auth/change-password",
                json={"current_password": password, "new_password": PASSWORD},
                timeout=30.0,
            )
    with suppress(httpx.HTTPError):
        guarded_httpx_request(client, "PUT", f"{api_url}/webui/auth/protection", json={"require_password": False}, timeout=30.0)
