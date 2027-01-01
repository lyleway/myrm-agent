"""A stand-in desktop bundle: an executable that acts like the shell, or misacts on purpose.

[INPUT]
- the caller's two loopback ports and a temporary directory to build the bundle in
- the pid of the process the stand-in lives and dies with (default: the process building the bundle)

[OUTPUT]
- Ports: the two ports a stand-in shell serves on
- stand_in_bundle(): a macOS `.app` or Linux `squashfs-root`-style directory whose executable starts a backend and a
  frontend as children on those ports, with a chosen behaviour (healthy, crash, leaky, ...), page, data and
  channel API; the shell and both servers exit on their own once the owner process is gone

[POS]
Test double for scripts/ci/desktop-release/smoke_launch_shell.py: the smoke has to be shown to fail on every way the
product can misbehave, which a real bundle cannot be made to do on demand. POSIX only (the stand-in is a script that
the OS starts through its shebang). A test run that is killed mid-test never reaches the smoke's own cleanup, and a
stand-in is an endless loop holding two ports, so each stand-in watches its owner and leaves with it.
"""

from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path
from typing import Protocol


class Ports(Protocol):
    backend: int
    frontend: int


_SERVER = """
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

role, port, frontend, data, channels = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
OWNER = int(sys.argv[6])
PAGE = b'<script src="/assets/app.js"></script>' if frontend != "bare" else b"<html></html>"
STARTED = time.monotonic()
# The lists the backend builds from its bundled data, in the two response shapes the real API uses.
LISTS = {
    "/api/v1/skills/": {"skills": [{"id": "s"}], "total": 1},
    "/api/v1/agents/templates": {"success": True, "data": [{"id": "t"}]},
    "/api/v1/integrations/catalog": {"success": True, "data": {"entries": [{"id": "c"}], "total": 1}},
    "/api/v1/integrations/search/providers": {"success": True, "data": {"providers": [{"slug": "p"}]}},
}
CHANNELS = "/api/v1/channels/manage"
# A bundle without the Discord SDK refuses that type and says so; a defective one refuses more.
REFUSED = {"discord"} | ({"telegram", "slack"} if channels == "refusing" else set())


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if role == "backend" and self.path == "/health":
            self.reply(b"ok")
        elif role == "backend" and self.path in LISTS:
            self.reply_list(self.path)
        elif role == "backend" and self.path == CHANNELS + "/status":
            self.reply(json.dumps([{"name": "discord", "channelType": "discord", "status": "unavailable"}]).encode())
        elif role == "frontend" and self.path == "/":
            self.reply(PAGE)
        elif role == "frontend" and self.path == "/assets/app.js" and frontend == "complete":
            self.reply(b"//")
        else:
            self.send_error(404)

    def do_POST(self):
        if role != "backend" or self.path != CHANNELS + "/instances":
            self.send_error(404)
            return
        channel_type = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["channelType"]
        if channel_type in REFUSED:
            detail = f"Channel type '{channel_type}' unavailable (missing SDK?)"
            self.reply(json.dumps({"detail": detail}).encode(), 400)
        else:
            body = {"instanceId": "i-" + channel_type, "channelType": channel_type, "status": "disabled"}
            self.reply(json.dumps(body).encode(), 201)

    def do_DELETE(self):
        if role == "backend" and self.path.startswith(CHANNELS + "/instances/"):
            self.reply(b"", 204)
        else:
            self.send_error(404)

    def reply(self, body, status=200):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def reply_list(self, path):
        if data == "broken":
            self.send_error(500)
            return
        body = json.loads(json.dumps(LISTS[path]))
        withheld = data == "no-skills" or (data == "late-skills" and time.monotonic() - STARTED < 1.5)
        if withheld and path == "/api/v1/skills/":
            body["skills"] = []
        self.reply(json.dumps(body).encode())

    def log_message(self, *args):
        pass


def exit_with_owner():
    # Not tied to the shell: the leaky shell must be able to leave this server running for the smoke to find it.
    while True:
        time.sleep(0.5)
        try:
            os.kill(OWNER, 0)
        except (ProcessLookupError, PermissionError):  # EPERM: the pid now belongs to another user's process
            os._exit(0)


threading.Thread(target=exit_with_owner, daemon=True).start()
HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""

_SHELL = """#!{python}
import os
import signal
import subprocess
import sys
import time

BEHAVIOUR = "{behaviour}"
OWNER = {owner}
# Where the shell was started, for the test to read back; next to the executable is the one place a stand-in may write.
with open(os.path.join(os.path.dirname(os.path.realpath(sys.argv[0])), "cwd.txt"), "w") as record:
    record.write(os.getcwd())
if BEHAVIOUR == "crash":
    print("boom: cannot create the main window", flush=True)
    sys.exit(3)
if BEHAVIOUR == "canonical-path-only" and os.path.realpath(sys.argv[0]) != sys.argv[0]:
    # What Tauri does on macOS: a starting binary behind a symlink leaves the shell without its resources.
    print("Failed to resolve sidecar path: unknown path", flush=True)
    sys.exit(3)

SERVERS = [("backend", {backend})] + ([] if BEHAVIOUR == "backend-only" else [("frontend", {frontend})])
children = [
    subprocess.Popen([sys.executable, "-c", {server!r}, role, str(port), "{page}", "{data}", "{channels}", str(OWNER)])
    for role, port in SERVERS
]


def quit_(*_args):
    if BEHAVIOUR != "leaky":
        for child in children:
            child.terminate()
            child.wait()
    sys.exit(0)


def owner_alive():
    try:
        os.kill(OWNER, 0)
    except (ProcessLookupError, PermissionError):  # EPERM: the pid now belongs to another user's process
        return False
    return True


signal.signal(signal.SIGTERM, quit_)
# The test that built this bundle can be killed without a chance to stop the shell; nothing may outlive it.
while owner_alive():
    time.sleep(0.2)
quit_()
"""


def stand_in_bundle(
    tmp_path: Path,
    ports: Ports,
    *,
    behaviour: str = "healthy",
    page: str = "complete",
    data: str = "full",
    channels: str = "healthy",
    executable: str = "AppRun",
    owner_pid: int | None = None,
) -> Path:
    """A bundle whose executable acts like the shell: it starts the backend and the static SPA server as children.

    The shell and its servers exit once ``owner_pid`` (default: this process) no longer exists.
    """
    is_app = executable.startswith("Contents/")
    bundle = tmp_path / ("MyrmAgent.app" if is_app else "squashfs-root")
    shell = bundle / executable
    shell.parent.mkdir(parents=True)
    if is_app:
        (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": shell.name}))
    shell.write_text(
        _SHELL.format(
            python=sys.executable,
            behaviour=behaviour,
            owner=os.getpid() if owner_pid is None else owner_pid,
            backend=ports.backend,
            frontend=ports.frontend,
            server=_SERVER,
            page=page,
            data=data,
            channels=channels,
        ),
        encoding="utf-8",
    )
    shell.chmod(0o755)
    return bundle
