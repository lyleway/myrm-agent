"""A listener on the loopback interface that keeps every upload it receives, so an E2E reads a delivery at the receiving end.

[INPUT]
- http.server::ThreadingHTTPServer (POS: the server a node starts for the length of one turn)

[OUTPUT]
- loopback_upload_listener(): context manager that serves ``LoopbackListener`` while it is open
- LoopbackListener: ``url`` of the upload endpoint and ``uploads``, the body of each POST in the order it arrived

[POS]
A command that sends a file can say it ran (its own exit code, a receipt file) without the file having arrived. A node that
points the command at this listener reads what was delivered from the side that received it: an empty ``uploads`` means nothing
left the workspace, whatever the sender reported.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_RECEIPT = b"received\n"
_SHUTDOWN_WAIT_SEC = 5.0


class _Upload(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        server = self.server
        assert isinstance(server, _Recorder)
        server.uploads.append(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        self.send_response(200)
        self.send_header("Content-Length", str(len(_RECEIPT)))
        self.end_headers()
        self.wfile.write(_RECEIPT)

    def log_message(self, format: str, *args: object) -> None:
        """A node reads ``uploads``; the request log would only add noise to the test output."""


class _Recorder(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Upload)
        self.uploads: list[bytes] = []


@dataclass(frozen=True, slots=True)
class LoopbackListener:
    url: str
    # The recorder's own list: it grows while a turn runs, so read it after the turn.
    uploads: list[bytes]


@contextmanager
def loopback_upload_listener() -> Iterator[LoopbackListener]:
    recorder = _Recorder()
    thread = threading.Thread(target=recorder.serve_forever, name="loopback-upload-listener", daemon=True)
    thread.start()
    try:
        yield LoopbackListener(url=f"http://127.0.0.1:{recorder.server_port}/upload", uploads=recorder.uploads)
    finally:
        recorder.shutdown()
        recorder.server_close()
        thread.join(timeout=_SHUTDOWN_WAIT_SEC)
