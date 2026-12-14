"""The production wiki clip routes over a temporary vault, reachable by a real browser extension over real HTTP.

[INPUT]
- uvicorn (POS: serves the routes inside the test's event loop, so the extension reaches them over a real socket)
- tests.support.minimal_app::build_minimal_app (POS: the wiki routes without the rest of the server)
- app.api.wiki.router::_get_wiki_archiver (POS: the archiver dependency, bound to the temporary vault)
- app.services.wiki.memory_to_wiki::MemoryToWikiArchiver (POS: the production archiver over the temporary vault)
- tests.support.extension_real_browser::wait_until (POS: bounded polling for asynchronous conditions)

[OUTPUT]
- WikiClipServer: ``server_url`` is the address the extension is given, ``raw_files()`` lists what the clips stored and
  ``read()`` returns one of them
- wiki_clip_server(): serves the clip routes for the length of a block

[POS]
The server side of the real-browser clip e2e tests. The routes, the job runner and the clip gate are the production ones;
only the vault lives in a temporary directory. A clip compiles nothing, so the archiver's model is never called.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import uvicorn

from app.services.wiki.memory_to_wiki import MemoryToWikiArchiver
from tests.support.extension_real_browser import wait_until
from tests.support.minimal_app import build_minimal_app


class WikiClipServer:
    """A running clip server: where the extension finds it and what its vault holds."""

    def __init__(self, port: int, vault_dir: Path) -> None:
        self._port = port
        self._vault_dir = vault_dir

    @property
    def server_url(self) -> str:
        """The address as the extension stores it: the WebSocket form, from which it derives the HTTP base of the clip routes."""
        return f"ws://127.0.0.1:{self._port}"

    def raw_files(self) -> list[str]:
        """The raw files the clips stored, relative to the vault."""
        return sorted(str(path.relative_to(self._vault_dir)) for path in (self._vault_dir / "raw").rglob("*") if path.is_file())

    def read(self, relative_path: str) -> str:
        """The text of one stored raw file, named as ``raw_files()`` names it."""
        return (self._vault_dir / relative_path).read_text(encoding="utf-8")


@asynccontextmanager
async def wiki_clip_server(vault_dir: Path) -> AsyncIterator[WikiClipServer]:
    from app.api.wiki.router import _get_wiki_archiver

    archiver = MemoryToWikiArchiver(MagicMock(), wiki_dir=str(vault_dir))
    archiver._structure.ensure_structure()
    app = build_minimal_app(preset="wiki")

    async def _archiver() -> MemoryToWikiArchiver:
        return archiver

    app.dependency_overrides[_get_wiki_archiver] = _archiver
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="off", timeout_graceful_shutdown=2)
    server = uvicorn.Server(config)
    with patch("app.services.wiki.vault.get_wiki_structure", return_value=archiver._structure):
        task = asyncio.create_task(server.serve())

        async def started() -> bool:
            if task.done():
                task.result()
                raise AssertionError("The clip server stopped before it started")
            return server.started

        await wait_until(started, "the clip server to listen", timeout=30.0)
        try:
            yield WikiClipServer(server.servers[0].sockets[0].getsockname()[1], vault_dir)
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=15.0)
