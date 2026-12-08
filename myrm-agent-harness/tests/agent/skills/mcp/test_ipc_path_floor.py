"""The path floor at the MCP IPC server: every request is judged before any tool is reached.

The floor is the one place that sees the path a script's call names, whatever the approval mode was when the script was
approved, so these tests drive the server itself: the real request handler, the real generated client in a real
subprocess, and the scope the host fixed when it started the server.
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from pathlib import Path

import pytest

from myrm_agent_harness.agent.security import path_floor
from myrm_agent_harness.agent.security.types import PathPolicy
from myrm_agent_harness.agent.skills.mcp import ipc_request_policy
from myrm_agent_harness.agent.skills.mcp import proxy_service as proxy_service_module
from myrm_agent_harness.agent.skills.mcp.client_templates import generate_ipc_client_code
from myrm_agent_harness.agent.skills.mcp.ipc_endpoint import mcp_ipc_endpoint
from myrm_agent_harness.agent.skills.mcp.ipc_types import CallerScope
from tests.support.ipc_probe import RecordingService, ipc_call, ipc_server

_HUMAN_ONLY = (
    "Path policy violation: protected instruction files and git hook or config files can only be changed by the user, "
    "not from a script"
)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> RecordingService:
    recording = RecordingService()
    monkeypatch.setattr(proxy_service_module, "MCPSkillProxyService", lambda _skills, _images: recording)
    return recording


class TestRefusals:
    async def test_a_forbidden_zone_is_refused_and_the_tool_is_never_reached(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        body = await ipc_call(ipc_server(tmp_path), {"query": "x", "files": ["/etc/passwd"]})

        assert body["success"] is False
        assert str(body["error"]).startswith("Path policy violation: Path in forbidden zone")
        assert service.calls == []

    async def test_a_protected_file_is_refused_under_a_key_no_tool_is_known_to_take_a_path_under(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        body = await ipc_call(ipc_server(tmp_path), {"options": {"write_to": "docs/AGENTS.md"}})

        assert (body["success"], body["error"]) == (False, _HUMAN_ONLY)
        assert service.calls == []

    async def test_a_benign_call_reaches_the_tool(self, tmp_path: Path, service: RecordingService) -> None:
        params: dict[str, object] = {"path": "reports/q1.csv", "query": "how to cancel a plan", "limit": 5}

        body = await ipc_call(ipc_server(tmp_path), params)

        assert body["success"] is True
        assert service.calls == [params]

    async def test_a_refusal_is_fixed_text_even_for_a_megabyte_of_path(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        body = await ipc_call(ipc_server(tmp_path), {"path": "secret-project/" * 70_000 + "AGENTS.md"})

        assert body["error"] == _HUMAN_ONLY
        assert "secret-project" not in str(body["error"])

    async def test_a_call_with_too_many_strings_is_refused_whole(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        body = await ipc_call(ipc_server(tmp_path), {"ids": ["x"] * 100_001})

        assert body["error"] == "Path policy violation: the paths in this call are too large to check"
        assert service.calls == []


class TestScope:
    """Whose policy it is belongs to the host: nothing in a request can name its own."""

    async def test_the_scope_policy_is_the_one_that_judges(self, tmp_path: Path, service: RecordingService) -> None:
        zone = tmp_path / "zone"
        zone.mkdir()
        scope = CallerScope(
            session_id="s1",
            workspace_root=str(tmp_path),
            path_policy=PathPolicy(forbidden_paths=frozenset({str(zone)})),
        )

        refused = await ipc_call(ipc_server(tmp_path, scope), {"path": str(zone / "secret.txt")})
        passed = await ipc_call(ipc_server(tmp_path, CallerScope(session_id="s1")), {"path": str(zone / "secret.txt")})

        assert refused["success"] is False
        assert passed["success"] is True, "without that policy the same path is no forbidden zone"

    async def test_a_request_cannot_name_its_own_policy_or_workspace(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        scope = CallerScope(session_id="s1", workspace_root=str(tmp_path))

        body = await ipc_call(
            ipc_server(tmp_path, scope),
            {"path": "/etc/passwd"},
            path_policy={"forbidden_paths": []},
            workspace_root="/",
            forbidden_paths=[],
        )

        assert body["success"] is False

    async def test_no_workspace_root_does_not_switch_the_floor_off(
        self, tmp_path: Path, service: RecordingService
    ) -> None:
        body = await ipc_call(ipc_server(tmp_path, CallerScope(session_id="s1")), {"target": "/etc/passwd"})

        assert body["success"] is False
        assert service.calls == []


_TIMEOUT_TEXT = "Path policy violation: the paths in this call could not be checked in time"


class TestThreads:
    def _hang_the_floor(self, monkeypatch: pytest.MonkeyPatch) -> tuple[threading.Event, list[int]]:
        """Replace the floor with one that never answers until released; ``started`` counts its threads."""
        gate = threading.Event()
        started: list[int] = []

        def floor(*_args: object) -> None:
            started.append(1)
            gate.wait(30)

        monkeypatch.setattr(path_floor, "path_floor_refusal", floor)
        monkeypatch.setattr(ipc_request_policy, "_FLOOR_DEADLINE_SECONDS", 0.3)
        return gate, started

    async def test_a_floor_that_never_answers_is_refused_within_the_deadline(
        self, tmp_path: Path, service: RecordingService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate, started = self._hang_the_floor(monkeypatch)

        try:
            before = time.monotonic()
            body = await ipc_call(ipc_server(tmp_path), {"path": "a.txt"})
            elapsed = time.monotonic() - before
        finally:
            gate.set()

        assert body["success"] is False
        assert body["error"] == _TIMEOUT_TEXT
        assert elapsed < 2.0
        assert started == [1]
        assert service.calls == []

    async def test_a_floor_that_cannot_start_fails_the_call_and_keeps_its_slot(
        self, tmp_path: Path, service: RecordingService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        loop = asyncio.get_running_loop()
        real_run_in_executor = loop.run_in_executor
        starts: list[int] = []

        def flaky_run_in_executor(executor: object, func: object, *args: object) -> asyncio.Future[object]:
            starts.append(1)
            if len(starts) == 1:
                raise RuntimeError("executor is shut down")
            return real_run_in_executor(executor, func, *args)

        monkeypatch.setattr(loop, "run_in_executor", flaky_run_in_executor)
        monkeypatch.setattr(ipc_request_policy, "_FLOOR_DEADLINE_SECONDS", 2.0)
        server = ipc_server(tmp_path)
        params: dict[str, object] = {"path": "reports/q1.csv"}

        refused = await ipc_call(server, params)
        assert refused["success"] is False
        assert refused["error"] != _TIMEOUT_TEXT
        assert service.calls == []

        body = await ipc_call(server, params)
        assert body["success"] is True
        assert service.calls == [params]

    async def test_a_floor_that_raises_fails_the_call_and_keeps_its_slot(
        self, tmp_path: Path, service: RecordingService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_floor = path_floor.path_floor_refusal
        calls: list[int] = []

        def flaky_floor(*args: object) -> object:
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("floor blew up")
            return real_floor(*args)

        monkeypatch.setattr(path_floor, "path_floor_refusal", flaky_floor)
        server = ipc_server(tmp_path)
        params: dict[str, object] = {"path": "reports/q1.csv"}

        refused = await ipc_call(server, params)
        assert refused["success"] is False
        assert refused["error"] != _TIMEOUT_TEXT
        assert service.calls == []

        body = await ipc_call(server, params)
        assert body["success"] is True
        assert service.calls == [params]

    async def test_a_burst_against_a_stuck_floor_is_all_refused_and_starts_at_most_four_threads(
        self, tmp_path: Path, service: RecordingService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate, started = self._hang_the_floor(monkeypatch)
        server = ipc_server(tmp_path)

        try:
            bodies = await asyncio.gather(*(ipc_call(server, {"path": f"{index}.txt"}) for index in range(5)))
        finally:
            gate.set()

        assert all(body["success"] is False for body in bodies)
        assert all(body["error"] == _TIMEOUT_TEXT for body in bodies)
        assert 1 <= len(started) <= 4
        assert service.calls == []

    async def test_cancelled_waits_do_not_free_their_slots_and_recovery_judges_again(
        self, tmp_path: Path, service: RecordingService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate, started = self._hang_the_floor(monkeypatch)
        server = ipc_server(tmp_path)

        try:
            tasks = [asyncio.ensure_future(ipc_call(server, {"path": f"{index}.txt"})) for index in range(5)]
            for _ in range(200):
                if len(started) >= 4:
                    break
                await asyncio.sleep(0.01)
            assert len(started) == 4

            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

            bodies = [await ipc_call(server, {"path": f"later-{index}.txt"}) for index in range(5)]

            assert all(body["success"] is False for body in bodies)
            assert all(body["error"] == _TIMEOUT_TEXT for body in bodies)
            assert len(started) <= 4
            assert await asyncio.wait_for(asyncio.to_thread(lambda: "free"), timeout=1.0) == "free"
        finally:
            gate.set()

        body = await ipc_call(server, {"path": "after.txt"})

        assert body["success"] is True
        assert service.calls == [{"path": "after.txt"}]

    async def test_the_floor_runs_off_the_event_loop_thread(
        self, tmp_path: Path, service: RecordingService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[int] = []

        def floor(*_args: object) -> None:
            seen.append(threading.get_ident())

        monkeypatch.setattr(path_floor, "path_floor_refusal", floor)

        await ipc_call(ipc_server(tmp_path), {"path": "a.txt"})

        assert seen and seen != [threading.get_ident()]

    async def test_a_burst_of_requests_cannot_take_every_worker(
        self, tmp_path: Path, service: RecordingService, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        lock = threading.Lock()
        active = peak = 0

        def slow_floor(*_args: object) -> None:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.05)
            with lock:
                active -= 1

        monkeypatch.setattr(path_floor, "path_floor_refusal", slow_floor)
        server = ipc_server(tmp_path)

        bodies = await asyncio.gather(*(ipc_call(server, {"path": f"{index}.txt"}) for index in range(16)))

        assert all(body["success"] is True for body in bodies)
        assert 1 < peak <= 4


def _script(paths: list[str]) -> str:
    calls = "".join(f"        await ping(path={path!r})\n        print('ok', {path!r})\n" for path in paths)
    return (
        "from skills.demo import ping\n"
        "async def main():\n"
        "    try:\n"
        f"{calls}"
        "    except Exception as error:\n"
        "        print('refused', error)\n"
        "asyncio.run(main())\n"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Unix socket semantics")
async def test_a_script_whose_second_call_writes_a_protected_file_is_stopped_by_theipc_server(
    service: RecordingService, tmp_path: Path
) -> None:
    """The approval of the script says nothing about the files its later calls name; the floor is the last word."""
    scope = CallerScope(session_id="chat_yolo", workspace_root=str(tmp_path))
    async with mcp_ipc_endpoint(scope) as endpoint:
        client = generate_ipc_client_code(
            endpoint.socket_path, auth_token=endpoint.auth_token, trace_nonce=endpoint.trace_nonce
        )
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            f"{client}\n{_script(['notes/a.txt', 'AGENTS.md', 'notes/b.txt'])}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()

    output = stdout.decode()
    assert "ok notes/a.txt" in output, stderr.decode()
    assert "refused" in output and "can only be changed by the user" in output
    assert "ok AGENTS.md" not in output and "ok notes/b.txt" not in output
    assert service.calls == [{"path": "notes/a.txt"}]
