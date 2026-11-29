"""A local page for live browser E2E tests, and the record of what its controls did.

[INPUT]
- http.server (stdlib): serves the page and receives the control events the page posts back

[OUTPUT]
- BrowserRefLab: context manager that serves the page on a loopback port; ``url`` is the page, ``events_of(kind)`` is what
  the page's own scripts reported about the controls the browser hit

[POS]
Server pytest-only support of the live native-ref tests: ``tests/api/agent/test_browser_native_refs_live_api_e2e.py`` and
``tests/e2e/test_browser_native_refs_approval_chrome_e2e.py``. The page has a name field with a save button and three rows
whose buttons all read "Remove", so only an element ref (never a role and name) tells the rows apart; the page reports
which control was really hit, which is what the tests trust instead of the model's words.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType

ROW_NAMES = ("Alpha", "Beta", "Gamma")

_PAGE = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>Native Ref Lab</title></head>
<body>
<h1>Native Ref Lab</h1>
<label for="name">Your name</label>
<input id="name" type="text">
<button id="save" type="button">Save name</button>
<p>Greeting: <output id="greeting">(none)</output></p>
<ul id="rows">
  <li data-row="Alpha"><span>Alpha</span> <button type="button">Remove</button></li>
  <li data-row="Beta"><span>Beta</span> <button type="button">Remove</button></li>
  <li data-row="Gamma"><span>Gamma</span> <button type="button">Remove</button></li>
</ul>
<script>
const report = (event) => fetch('/event', {
  method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify(event),
});
document.getElementById('save').addEventListener('click', () => {
  const name = document.getElementById('name').value;
  document.getElementById('greeting').textContent = 'Hello, ' + name;
  report({kind: 'save', name});
});
document.querySelectorAll('#rows li').forEach((row) => {
  row.querySelector('button').addEventListener('click', () => {
    report({kind: 'remove', row: row.dataset.row});
    row.remove();
  });
});
</script>
</body>
</html>
"""


class _Handler(BaseHTTPRequestHandler):
    server: _LabServer

    def do_GET(self) -> None:  # noqa: N802 - http.server dispatches by this name
        body = _PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802 - http.server dispatches by this name
        length = int(self.headers.get("Content-Length", "0"))
        event = json.loads(self.rfile.read(length) or b"{}")
        if isinstance(event, dict):
            self.server.events.append({str(key): str(value) for key, value in event.items()})
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - signature of the base class
        """Keep the pytest output free of one access-log line per request."""


class _LabServer(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.events: list[dict[str, str]] = []


class BrowserRefLab:
    """Serves the lab page for the length of a ``with`` block."""

    def __init__(self) -> None:
        self._server = _LabServer()
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/"

    def events_of(self, kind: str) -> list[dict[str, str]]:
        """What the page reported for *kind* (``save`` or ``remove``), oldest first."""
        return [event for event in list(self._server.events) if event.get("kind") == kind]

    def __enter__(self) -> BrowserRefLab:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5.0)
