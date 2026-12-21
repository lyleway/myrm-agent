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

import httpx

from tests.support.chrome_mcp_e2e import ChromeMcpClient, McpPage, guarded_httpx_request
from tests.support.webui_link_browser import PASSWORD, USERNAME

STREAM_ENDED = "ended"
STREAM_FAILED = "error"
SOCKET_OPEN = "open"
SOCKET_CLOSED = "closed"
_POLL_SEC = 0.25

# `__NAME__` is the window property the probe publishes itself under; `__CREDENTIALS__` is `include` for a request that carries
# the session cookie and `omit` for one that is only a machine's own loopback request.
_START_STREAM_PROBE_JS = """(() => {
  const startedAt = performance.now();
  const probe = { status: 'pending', httpStatus: null, contentType: null, bytes: 0, elapsedMs: null, error: null };
  const settle = (status) => {
    probe.status = status;
    probe.elapsedMs = Math.round(performance.now() - startedAt);
  };
  window.__NAME__ = probe;
  fetch('/api/v1/workspace/stream', { credentials: '__CREDENTIALS__', headers: { Accept: 'text/event-stream' } })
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


def end_terminal(client: httpx.Client, api_url: str, password: str, terminal_id: str) -> None:
    """End a terminal a test opened. It belongs to the admin's session user, so it is ended from a fresh session of that user."""
    with suppress(httpx.HTTPError):
        signed_in = guarded_httpx_request(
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
