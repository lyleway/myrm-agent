"""A fixed local page for live browser E2E tests, and the record of what its controls did.

[INPUT]
- http.server (stdlib): serves the page and receives the control events the page posts back

[OUTPUT]
- LocalPageLab: context manager that serves one page on a loopback port; ``url`` is the page, ``events_of(kind)`` is what
  the page's own scripts reported about the controls the browser hit, ``requested_paths()`` is which addresses the browser
  asked for

[POS]
Base of the lab pages of the live browser tests (``browser_ref_lab.py``, ``browser_consent_lab.py``). A page reports a
control it was hit by with ``POST /event`` and a JSON object that has a ``kind``; the tests trust that record instead of
the model's account of what it did.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Self


class _Handler(BaseHTTPRequestHandler):
    server: _LabServer

    def do_GET(self) -> None:  # noqa: N802 - http.server dispatches by this name
        self.server.requested.append(self.path)
        body = self.server.page.encode()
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
    def __init__(self, page: str) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.page = page
        self.events: list[dict[str, str]] = []
        self.requested: list[str] = []


class LocalPageLab:
    """Serves one page for the length of a ``with`` block."""

    def __init__(self, page: str) -> None:
        self._server = _LabServer(page)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/"

    def events_of(self, kind: str) -> list[dict[str, str]]:
        """What the page reported for *kind*, oldest first."""
        return [event for event in list(self._server.events) if event.get("kind") == kind]

    def requested_paths(self) -> list[str]:
        """The path and query of every page the browser asked for, oldest first."""
        return list(self._server.requested)

    def __enter__(self) -> Self:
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
