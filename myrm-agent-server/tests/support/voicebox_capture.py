"""A Voicebox-protocol text-to-speech server that records every text it is asked to speak, for live voice E2E."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Not speech, only enough bytes for the voice bridge to take the reply as audio.
_AUDIO = b"\xff\xfb\x90\x00" + bytes(2048)


class VoiceboxCapture:
    """A context manager serving the Voicebox synthesis endpoint on a free loopback port; ``spoken`` lists what was asked."""

    def __init__(self) -> None:
        self.spoken: list[str] = []
        capture = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - http.server API
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length) or b"{}")
                capture.spoken.append(str(payload.get("text", "")))
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Content-Length", str(len(_AUDIO)))
                self.end_headers()
                self.wfile.write(_AUDIO)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> VoiceboxCapture:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
