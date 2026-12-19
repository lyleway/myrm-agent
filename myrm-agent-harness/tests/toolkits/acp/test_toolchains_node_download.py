"""IsolatedToolchainManager's Node.js download: a local HTTP server stands in for nodejs.org."""

from __future__ import annotations

import http.server
import io
import sys
import tarfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.toolchains import manager as manager_module
from myrm_agent_harness.toolkits.acp.toolchains.manager import IsolatedToolchainManager, ToolchainError

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="isolated toolchains are POSIX only")


class _NodeArchiveHandler(http.server.BaseHTTPRequestHandler):
    """Serves what the test sets on the class: an archive, an error status, or silence."""

    mode = "archive"
    payload = b""

    def do_GET(self) -> None:
        if self.mode == "missing":
            self.send_error(404)
        elif self.mode == "stall":
            threading.Event().wait(5)
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(len(self.payload)))
            self.end_headers()
            self.wfile.write(self.payload)

    def log_message(self, *_: object) -> None:
        return


@pytest.fixture
def node_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[type[_NodeArchiveHandler]]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _NodeArchiveHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/node.tar.gz"
    monkeypatch.setattr(IsolatedToolchainManager, "_get_node_download_url", lambda self: url)
    _NodeArchiveHandler.mode = "archive"
    _NodeArchiveHandler.payload = b""
    yield _NodeArchiveHandler
    server.shutdown()
    server.server_close()


def _node_archive(folder: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in (("bin/node", b"#!/bin/sh\n"), ("bin/npm", b"#!/bin/sh\n")):
            info = tarfile.TarInfo(name=f"{folder}/{name}")
            info.size = len(content)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


class TestNodeDownload:
    async def test_skips_when_node_is_already_present(self, manager: IsolatedToolchainManager) -> None:
        assert [m async for m in manager._ensure_node()] == ["Node.js environment already exists."]

    async def test_downloads_and_extracts_into_the_node_dir(
        self, tmp_path: Path, node_server: type[_NodeArchiveHandler]
    ) -> None:
        toolchain = IsolatedToolchainManager(tmp_path / "fresh")
        node_server.payload = _node_archive("node-vX-os-arch")

        messages = [m async for m in toolchain._ensure_node()]

        assert messages[-1] == "Node.js environment setup complete."
        assert (toolchain.node_dir / "bin" / "node").is_file()
        assert not (toolchain.base_dir / "node.tar.gz").exists()

    async def test_an_http_error_names_the_url_and_the_status(
        self, tmp_path: Path, node_server: type[_NodeArchiveHandler]
    ) -> None:
        toolchain = IsolatedToolchainManager(tmp_path / "fresh")
        node_server.mode = "missing"
        with pytest.raises(ToolchainError, match=r"answered HTTP 404"):
            _ = [m async for m in toolchain._ensure_node()]

    async def test_a_stalled_connection_gives_up(
        self, tmp_path: Path, node_server: type[_NodeArchiveHandler], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        toolchain = IsolatedToolchainManager(tmp_path / "fresh")
        node_server.mode = "stall"
        monkeypatch.setattr(manager_module, "DOWNLOAD_IDLE_SECONDS", 0.4)
        with pytest.raises(ToolchainError, match=r"Could not download Node\.js"):
            _ = [m async for m in toolchain._ensure_node()]
        assert not (toolchain.base_dir / "node.tar.gz").exists()

    async def test_a_damaged_archive_is_reported_and_cleaned_up(
        self, tmp_path: Path, node_server: type[_NodeArchiveHandler]
    ) -> None:
        toolchain = IsolatedToolchainManager(tmp_path / "fresh")
        node_server.payload = b"this is not a tarball"
        with pytest.raises(ToolchainError, match="damaged"):
            _ = [m async for m in toolchain._ensure_node()]
        assert not (toolchain.base_dir / "node.tar.gz").exists()

    async def test_only_http_and_https_urls_are_fetched(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        toolchain = IsolatedToolchainManager(tmp_path / "fresh")
        monkeypatch.setattr(IsolatedToolchainManager, "_get_node_download_url", lambda self: "file:///etc/passwd")
        with pytest.raises(ToolchainError, match="only http and https"):
            _ = [m async for m in toolchain._ensure_node()]
