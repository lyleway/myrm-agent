"""A command named the way a person types it starts on Windows, and an argument stays what it was given.

Windows finds ``gemini`` only as the ``gemini.cmd`` that npm wrote, and hands the arguments of a batch file to cmd.exe,
which runs ``&`` as a second command and ``>`` as a write to a file. These run on a Windows host against what npm really
writes: the shim of each CLI the contract job installs, and a package of their own whose program prints the arguments it
received, given the characters cmd.exe reads as syntax.

Run with ``-m integration``. A CLI that is not installed skips its test, unless ``MYRM_CONTRACT_REQUIRE_CLIS`` names it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from myrm_agent_harness.toolkits.acp.drivers import all_drivers
from myrm_agent_harness.toolkits.acp.runtime.pool import RuntimePool
from myrm_agent_harness.toolkits.acp.runtime.process import ManagedProcess, UnsafeLaunchError, spawn_managed_process
from myrm_agent_harness.toolkits.acp.runtime.windows_launch import resolve_launch
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, RuntimeConfig, RuntimeEventType
from tests.toolkits.acp.cli_contract import cli_binary
from tests.toolkits.acp.runtime.acp._fakes import ASK_MODE, MOCK_AGENT, run_turn

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform != "win32", reason="what Windows does to a command line"),
]

# A cold start of a Node CLI on a loaded runner is slow; a process that has not ended in this time has failed.
_RUN_SECONDS = 180
_INSTALL_SECONDS = 300
# Every one of these is read by cmd.exe as syntax when it reaches a batch file.
_HOSTILE = [
    "a&echo>pwned.txt",
    'x" & echo INJECTED> marker.txt & "',
    "100%PATH%",
    "x|y",
    "<z>",
    "q^w",
    "--add-dir=C:\\R&D\\x",
    'model="o3"',
    "two words",
    "C:\\some dir\\",
]


async def _run(argv: list[str], env: dict[str, str], cwd: Path) -> tuple[list[str], str, int | None]:
    """What a process prints on stdout (by line), on stderr, and how it ended."""
    async with asyncio.timeout(_RUN_SECONDS), spawn_managed_process(argv, env=env, cwd=str(cwd)) as process:
        lines = await _lines(process)
        code = await process.wait()
        return lines, process.stderr_text, code


async def _lines(process: ManagedProcess) -> list[str]:
    return [line async for line in process.lines() if line is not None]  # no idle tick is asked for, so none arrives


def _text_of(path: str) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


@pytest.mark.parametrize("backend", [spec.backend for spec in all_drivers()])
async def test_the_bare_name_of_a_cli_starts_it_as_what_its_shim_runs_and_not_through_cmd_exe(
    backend: str, tmp_path: Path
) -> None:
    shim = cli_binary(backend)  # skips, or fails when the contract requires the CLI
    env = dict(os.environ)

    argv = resolve_launch(backend, ["--version"], env)

    assert Path(argv[0]).suffix.lower() == ".exe", (
        f"{backend} would go through cmd.exe: {shim} reads {_text_of(shim)!r}"
    )
    lines, stderr, code = await _run(argv, env, tmp_path)
    assert code == 0, (lines, stderr)
    assert re.search(r"\d+\.\d+", "\n".join([*lines, stderr])), (lines, stderr)


@pytest.fixture
def probe_env(tmp_path: Path) -> dict[str, str]:
    """An environment whose PATH has ``launchprobe``, installed by npm as any package is: a shim and a node script."""
    npm = shutil.which("npm")
    assert npm is not None, "npm is needed to install the package the launch contract starts"
    root = tmp_path / "probe"
    root.mkdir()
    package = root / "package"
    (package / "bin").mkdir(parents=True)
    manifest = {"name": "launch-probe", "version": "1.0.0", "bin": {"launchprobe": "bin/cli.js"}}
    (package / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    script = "#!/usr/bin/env node\nprocess.stdout.write(JSON.stringify(process.argv.slice(2)) + '\\n');\n"
    (package / "bin" / "cli.js").write_text(script, encoding="utf-8")
    quiet = ["--no-audit", "--no-fund", "--no-update-notifier"]
    packed = subprocess.run(
        [npm, "pack", str(package), "--pack-destination", str(root), *quiet],
        capture_output=True,
        text=True,
        check=True,
        cwd=root,
        timeout=_INSTALL_SECONDS,
    )
    tarball = root / packed.stdout.strip().splitlines()[-1]
    prefix = root / "prefix"
    subprocess.run(
        [npm, "install", "--global", "--prefix", str(prefix), str(tarball), *quiet],
        capture_output=True,
        text=True,
        check=True,
        cwd=root,
        timeout=_INSTALL_SECONDS,
    )
    return {**os.environ, "PATH": os.pathsep.join([str(prefix), os.environ["PATH"]])}


async def test_the_arguments_of_a_real_npm_shim_arrive_as_they_were_given_and_run_nothing(
    probe_env: dict[str, str], tmp_path: Path
) -> None:
    argv = resolve_launch("launchprobe", _HOSTILE, probe_env)

    assert Path(argv[0]).name.lower() == "node.exe", argv[:2]
    lines, stderr, code = await _run(argv, probe_env, tmp_path)

    assert code == 0, (lines, stderr)
    assert [json.loads(line) for line in lines] == [_HOSTILE]
    assert list(tmp_path.glob("*.txt")) == [], "an argument was run by cmd.exe"


async def test_a_batch_file_gets_arguments_cmd_exe_leaves_alone_and_is_refused_the_others(tmp_path: Path) -> None:
    agent = tmp_path / "bin" / "agent.cmd"
    agent.parent.mkdir()
    agent.write_text("@echo off\r\necho %*\r\n", encoding="utf-8", newline="")
    env = {**os.environ, "PATH": os.pathsep.join([str(agent.parent), os.environ["PATH"]])}

    lines, _, code = await _run(["agent", "--flag", "two words"], env, tmp_path)
    assert (code, lines) == (0, ['--flag "two words"'])

    # Without the refusal this argument would be run: cmd.exe reads it as ``echo`` writing to a file.
    control = subprocess.run(
        [str(agent), "a&echo>ran.txt"], capture_output=True, check=False, cwd=tmp_path, timeout=_RUN_SECONDS
    )
    assert (tmp_path / "ran.txt").exists(), control
    (tmp_path / "ran.txt").unlink()

    with pytest.raises(UnsafeLaunchError, match=r"agent\.cmd is a batch file") as refusal:
        await _run(["agent", "a&echo>ran.txt"], env, tmp_path)
    assert not (tmp_path / "ran.txt").exists()
    assert refusal.value.error().code is AcpErrorCode.PROCESS_CRASHED


async def test_an_acp_agent_started_by_the_bare_name_of_its_batch_file_runs_a_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "mockagent.cmd").write_text(f'@"{sys.executable}" "{MOCK_AGENT}" %*\r\n', encoding="utf-8", newline="")
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), os.environ["PATH"]]))
    pool = RuntimePool(max_concurrent=1)
    pool.register(
        "agent",
        RuntimeConfig(
            backend_type="acp",
            command="mockagent",
            args=["--mode", ASK_MODE],
            timeout_seconds=_RUN_SECONDS,
            permission_mode="safe",
            ask_mode=ASK_MODE,
        ),
    )
    try:
        text, events = await run_turn(pool, [], workspace=tmp_path, agent="agent", prompt="hello")
    finally:
        await pool.close_all()

    assert RuntimeEventType.ERROR not in {event.type for event in events}, events
    assert text == "[echo] hello"


async def test_stopping_a_run_ends_the_agent_and_everything_it_started(tmp_path: Path) -> None:
    """A stopped run leaves nothing behind; the readings say what the stop costs the event loop on this host."""
    pid_file = tmp_path / "grandchild.pid"
    program = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "print('ready', flush=True)\n"
        "time.sleep(600)\n"
    )
    gaps: list[float] = []

    async def watch_the_loop() -> None:
        last = time.perf_counter()
        while True:
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    async with spawn_managed_process(
        [sys.executable, "-c", program], env=dict(os.environ), cwd=str(tmp_path)
    ) as process:
        async with asyncio.timeout(_RUN_SECONDS):
            async with contextlib.aclosing(process.lines()) as lines:
                assert await anext(lines) == "ready"
            grandchild = psutil.Process(int(pid_file.read_text()))
            watcher = asyncio.create_task(watch_the_loop())
            started = time.perf_counter()
            await process.terminate()
            took = time.perf_counter() - started
            watcher.cancel()

    _, alive = await asyncio.to_thread(psutil.wait_procs, [grandchild], timeout=10)
    print(f"stop on Windows: terminate() took {took:.3f}s, the event loop stood still for {max(gaps):.3f}s at most")
    assert alive == [], "the agent's own child outlived the stop"
    assert process.returncode is not None
