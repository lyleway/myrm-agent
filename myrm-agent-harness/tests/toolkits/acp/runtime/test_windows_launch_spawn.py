"""``spawn_managed_process`` on the command line the Windows rules resolve: a bare name starts the file it names, and a
batch file that cannot take its arguments starts nothing.

The platform is switched to Windows for the rules (``windows_launch``); the programs are shell scripts, so a real child
process runs for every case.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime import windows_launch
from myrm_agent_harness.toolkits.acp.runtime.process import (
    ProcessLaunchError,
    UnsafeLaunchError,
    spawn_managed_process,
)
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode


def _file(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in program is a shell script")


class TestSpawn:
    @pytest.fixture(autouse=True)
    def _on_windows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(windows_launch, "IS_WIN", True)

    @staticmethod
    def _program(directory: Path, name: str) -> Path:
        """A program that prints each argument it is given on a line of its own."""
        program = _file(directory / name, '#!/bin/sh\nfor argument in "$@"; do printf \'%s\\n\' "$argument"; done\n')
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
        return program

    async def test_a_bare_name_is_resolved_to_its_file_before_the_process_starts(self, tmp_path: Path) -> None:
        self._program(tmp_path, "agent.exe")
        env = {**os.environ, "PATH": os.pathsep.join([str(tmp_path), os.environ["PATH"]]), "PATHEXT": ".EXE"}

        async with spawn_managed_process(["agent", "one", "two words"], env=env, cwd=str(tmp_path)) as process:
            lines = [line async for line in process.lines() if line is not None]

        assert lines == ["one", "two words"]

    async def test_off_windows_the_operating_system_alone_looks_for_the_bare_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(windows_launch, "IS_WIN", False)
        self._program(tmp_path, "agent.exe")
        # Only tmp_path is on PATH: a program called ``agent`` that the host happens to have must not be found.
        env = {**os.environ, "PATH": str(tmp_path), "PATHEXT": ".EXE"}

        with pytest.raises(ProcessLaunchError, match="CLI executable not found: agent"):
            async with spawn_managed_process(["agent"], env=env, cwd=str(tmp_path)):
                pass

    async def test_a_batch_file_that_cannot_take_its_arguments_is_refused_and_nothing_starts(
        self, tmp_path: Path
    ) -> None:
        marker = tmp_path / "started"
        _file(tmp_path / "agent.cmd", f"#!/bin/sh\ntouch {marker}\n")
        env = {**os.environ, "PATH": str(tmp_path), "PATHEXT": ".CMD"}

        with pytest.raises(UnsafeLaunchError, match=r"agent\.cmd is a batch file") as refusal:
            async with spawn_managed_process(["agent", "hello & goodbye"], env=env, cwd=str(tmp_path)):
                pass

        assert not marker.exists()
        error = refusal.value.error()
        assert error.code is AcpErrorCode.PROCESS_CRASHED
        assert not error.retryable
        assert isinstance(refusal.value, ProcessLaunchError)

    async def test_a_missing_executable_is_still_the_not_installed_guidance(self, tmp_path: Path) -> None:
        env = {**os.environ, "PATH": str(tmp_path), "PATHEXT": ".EXE"}

        with pytest.raises(ProcessLaunchError, match="CLI executable not found: agent") as missing:
            async with spawn_managed_process(["agent"], env=env, cwd=str(tmp_path)):
                pass

        assert type(missing.value) is ProcessLaunchError
        assert missing.value.error().code is AcpErrorCode.BACKEND_NOT_FOUND
