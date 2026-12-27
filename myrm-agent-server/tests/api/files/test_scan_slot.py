"""The workspace scan limiter: one scan at a time per event loop, on a worker thread.

Mirrors `app.api.files.scan_slot` and the endpoints that take their turn on it.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.files import suggest
from app.api.files.browse import content, listing
from app.api.files.browse import search as browse_search
from app.api.files.browse.common import BrowseResponse, FileSearchResponse, FileTreeResponse
from app.api.files.scan_slot import run_scan
from app.services.chat.chat_service import ChatService
from tests.support.minimal_app import build_minimal_app

_TIMEOUT_SECONDS = 5.0


class Probe:
    """Blocking scans that record how many of them run at once and on which thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.running = 0
        self.peak = 0
        self.started: list[str] = []
        self.finished: list[str] = []
        self.threads: set[int] = set()

    def scan(self, name: str, gate: threading.Event | None = None) -> str:
        with self._lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
            self.started.append(name)
            self.threads.add(threading.get_ident())
        try:
            if gate is None:
                time.sleep(0.01)
            else:
                assert gate.wait(_TIMEOUT_SECONDS), "the test never opened the gate"
        finally:
            with self._lock:
                self.running -= 1
                self.finished.append(name)
        return name


async def until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + _TIMEOUT_SECONDS
    while not condition():
        assert time.monotonic() < deadline, "the condition never held"
        await asyncio.sleep(0.005)


async def settle() -> None:
    """Let every task that can make progress without waiting on a thread do so."""
    for _ in range(5):
        await asyncio.sleep(0)


async def test_six_concurrent_scans_never_overlap_and_run_in_arrival_order() -> None:
    probe = Probe()

    results = await asyncio.gather(*(run_scan(probe.scan, f"scan-{index}") for index in range(6)))

    assert results == [f"scan-{index}" for index in range(6)]
    assert probe.started == results
    assert probe.peak == 1


async def test_a_scan_runs_on_a_worker_thread_not_on_the_event_loop() -> None:
    probe = Probe()

    await run_scan(probe.scan, "scan")

    assert probe.threads
    assert threading.get_ident() not in probe.threads


def test_an_event_loop_that_comes_after_another_gets_a_slot_of_its_own() -> None:
    probe = Probe()

    async def burst() -> list[str]:
        return list(await asyncio.gather(run_scan(probe.scan, "a"), run_scan(probe.scan, "b")))

    assert asyncio.run(burst()) == ["a", "b"]
    assert asyncio.run(burst()) == ["a", "b"]
    assert probe.peak == 1


async def test_a_caller_cancelled_while_it_waits_for_its_turn_starts_nothing_and_holds_nothing() -> None:
    probe = Probe()
    gate = threading.Event()
    first = asyncio.create_task(run_scan(probe.scan, "first", gate))
    await until(lambda: probe.started == ["first"])
    queued = asyncio.create_task(run_scan(probe.scan, "queued"))
    after = asyncio.create_task(run_scan(probe.scan, "after"))
    await settle()

    queued.cancel()
    with pytest.raises(asyncio.CancelledError):
        await queued
    gate.set()

    assert await first == "first"
    assert await after == "after"
    assert probe.started == ["first", "after"]
    assert probe.peak == 1


async def test_a_caller_cancelled_while_its_scan_runs_hands_the_turn_on_when_the_thread_is_done() -> None:
    probe = Probe()
    gate = threading.Event()
    running = asyncio.create_task(run_scan(probe.scan, "running", gate))
    await until(lambda: probe.started == ["running"])
    next_in_line = asyncio.create_task(run_scan(probe.scan, "next"))
    await settle()

    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    await settle()
    waiting_started = list(probe.started)
    gate.set()

    assert waiting_started == ["running"]
    assert await next_in_line == "next"
    assert probe.finished == ["running", "next"]
    assert probe.peak == 1


async def test_a_failing_scan_raises_to_its_caller_and_hands_the_turn_on() -> None:
    probe = Probe()

    def fail() -> str:
        raise ValueError("unreadable")

    with pytest.raises(ValueError, match="unreadable"):
        await run_scan(fail)

    assert await run_scan(probe.scan, "next") == "next"


async def test_the_endpoints_take_turns_on_one_slot(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    probe = Probe()
    workspace = str(tmp_path)

    def list_directories(path: str) -> BrowseResponse:
        probe.scan("browse")
        return BrowseResponse(current=path, parent=None, entries=[])

    def list_tree(path: str, depth: int) -> FileTreeResponse:
        probe.scan("tree")
        return FileTreeResponse(root=path, entries=[], truncated=False)

    def search_workspace(workspace: str, q: str, limit: int) -> FileSearchResponse:
        probe.scan("search")
        return FileSearchResponse(results=[], total=0)

    def read_preview(path: str, workspace: str, download: bool) -> content._Preview:
        probe.scan("content")
        return content._Preview(path=path, media_type="text/plain", headers={}, content=b"")

    def existing_directory(workspace: str) -> str:
        probe.scan("exists")
        return workspace

    def suggest_workspace(workspace: str, query: str, kind: str, limit: int) -> list[suggest.ReferenceSuggestion]:
        probe.scan("suggest")
        return []

    async def get_chat_metadata(chat_id: str, *, include_trashed: bool = False) -> SimpleNamespace:
        return SimpleNamespace(id=chat_id, workspace_dir=workspace, project_id=None, agent_id=None)

    monkeypatch.setattr(listing, "_list_directories", list_directories)
    monkeypatch.setattr(listing, "_list_tree", list_tree)
    monkeypatch.setattr(browse_search, "_search_workspace", search_workspace)
    monkeypatch.setattr(content, "_read_preview", read_preview)
    monkeypatch.setattr(suggest, "_existing_directory", existing_directory)
    monkeypatch.setattr(suggest, "_suggest_workspace", suggest_workspace)
    monkeypatch.setattr(ChatService, "get_chat_metadata", get_chat_metadata)

    app = build_minimal_app(preset="files")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        responses = await asyncio.gather(
            client.get("/api/v1/files/browse", params={"path": workspace}),
            client.get("/api/v1/files/browse", params={"path": workspace}),
            client.get("/api/v1/files/browse/files", params={"path": workspace}),
            client.get("/api/v1/files/browse/files", params={"path": workspace}),
            client.get("/api/v1/files/browse/search", params={"q": "a", "workspace": workspace}),
            client.get("/api/v1/files/browse/content", params={"path": "a.txt", "workspace": workspace}),
            client.get("/api/v1/files/browse/content", params={"path": "b.txt", "workspace": workspace}),
            client.get("/api/v1/files/suggest", params={"chat_id": "chat_1", "q": "a", "source": "workspace"}),
            client.get("/api/v1/files/suggest", params={"chat_id": "chat_2", "q": "a", "source": "workspace"}),
        )

    assert [response.status_code for response in responses] == [200] * 9
    # The two suggestion requests come last in the queue, so the second one's check overlaps the first one's scan
    # unless that scan takes its turn on the slot.
    assert sorted(probe.started) == [
        "browse",
        "browse",
        "content",
        "content",
        "exists",
        "exists",
        "search",
        "suggest",
        "suggest",
        "tree",
        "tree",
    ]
    assert probe.peak == 1
