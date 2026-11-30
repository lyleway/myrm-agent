"""What a command becomes on its way to CreateProcess on Windows: found by the name a person types, and never a batch
file whose arguments cmd.exe would read as commands.

The rules run on a host of any OS (``windows=True``): the files are real, only the platform is a parameter. The spawn
tests (``test_windows_launch_spawn.py``) start real processes for what the rules resolved. Windows itself runs the same
rules against the real npm shims in ``test_real_cli_windows_launch.py``.
"""

from __future__ import annotations

import errno
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime import windows_launch
from myrm_agent_harness.toolkits.acp.runtime.acp.startup import StartRefusedError, launch_argv
from myrm_agent_harness.toolkits.acp.runtime.windows_launch import LaunchRefusedError, resolve_launch
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode
from tests.support.refused_lookups import refuse_lookups

# The shims npm 10 writes, as they are on disk (``{target}``: what the shim runs, relative to the shim): for a command
# whose file is a node script, and for one that is a program of its own (Claude Code ships an executable).
_NODE_SHIM = (
    "@ECHO off\r\n"
    "GOTO start\r\n"
    ":find_dp0\r\n"
    "SET dp0=%~dp0\r\n"
    "EXIT /b\r\n"
    ":start\r\n"
    "SETLOCAL\r\n"
    "CALL :find_dp0\r\n"
    "\r\n"
    'IF EXIST "%dp0%\\node.exe" (\r\n'
    '  SET "_prog=%dp0%\\node.exe"\r\n'
    ") ELSE (\r\n"
    '  SET "_prog=node"\r\n'
    "  SET PATHEXT=%PATHEXT:;.JS;=;%\r\n"
    ")\r\n"
    "\r\n"
    'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\{target}" %*\r\n'
)
_NATIVE_SHIM = (
    "@ECHO off\r\n"
    "GOTO start\r\n"
    ":find_dp0\r\n"
    "SET dp0=%~dp0\r\n"
    "EXIT /b\r\n"
    ":start\r\n"
    "SETLOCAL\r\n"
    "CALL :find_dp0\r\n"
    '"%dp0%\\{target}"   %*\r\n'
)
_PATHEXT = ".COM;.EXE;.BAT;.CMD"
# Arguments a person, a folder name or a channel message can carry; every one of them is read by cmd.exe as syntax.
_HOSTILE = [
    "a&echo>pwned.txt",
    'x" & echo INJECTED> marker.txt & "',
    "100%PATH%",
    "x|y",
    "<z>",
    "q^w",
    "--add-dir=C:\\R&D\\x",
    "two\nlines",
]
_SAFE = ["--output-format", "stream-json", 'model="o3"', "two words", "--add-dir=C:\\some dir\\x", "a=b"]


def _file(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="")
    return path


def _env(*directories: Path, pathext: str = _PATHEXT) -> dict[str, str]:
    return {"PATH": os.pathsep.join(str(directory) for directory in directories), "PATHEXT": pathext}


def _launch(command: str, args: list[str], env: dict[str, str]) -> list[str]:
    return resolve_launch(command, args, env, windows=True)


def _npm_shim(bin_dir: Path, name: str, target: str, script: Path, template: str = _NODE_SHIM) -> Path:
    """An npm shim called ``name`` in ``bin_dir`` that runs ``script``, which ``target`` names relative to the shim."""
    _file(script, "process.stdout.write('ok')\n")
    return _file(bin_dir / f"{name}.cmd", template.replace("{target}", target))


class TestOffWindows:
    def test_the_command_line_is_unchanged(self, tmp_path: Path) -> None:
        _file(tmp_path / "gemini.cmd")

        assert resolve_launch("gemini", ["--acp", *_HOSTILE], _env(tmp_path), windows=False) == [
            "gemini",
            "--acp",
            *_HOSTILE,
        ]


class TestWhereACommandIsFound:
    def test_a_bare_name_is_the_file_npm_wrote_for_it(self, tmp_path: Path) -> None:
        shim = _file(tmp_path / "gemini.cmd")
        _file(tmp_path / "gemini")  # npm also writes a script for POSIX shells, which Windows cannot run

        assert _launch("gemini", ["--acp"], _env(tmp_path)) == [str(shim), "--acp"]

    @pytest.mark.parametrize(("pathext", "winner"), [(".EXE;.CMD", "agent.exe"), (".CMD;.EXE", "agent.cmd")])
    def test_pathext_orders_the_files_of_one_name(self, tmp_path: Path, pathext: str, winner: str) -> None:
        _file(tmp_path / "agent.exe")
        _file(tmp_path / "agent.cmd")

        assert _launch("agent", [], _env(tmp_path, pathext=pathext)) == [str(tmp_path / winner)]

    def test_the_first_directory_of_path_that_has_the_command_wins(self, tmp_path: Path) -> None:
        first, second = tmp_path / "first", tmp_path / "second"
        _file(second / "agent.exe")
        _file(first / "agent.cmd")

        assert _launch("agent", [], _env(first, second)) == [str(first / "agent.cmd")]

    def test_an_executable_takes_any_argument(self, tmp_path: Path) -> None:
        program = _file(tmp_path / "agent.exe")

        assert _launch("agent", _HOSTILE, _env(tmp_path)) == [str(program), *_HOSTILE]

    def test_a_file_whose_extension_is_not_in_pathext_is_not_a_command(self, tmp_path: Path) -> None:
        _file(tmp_path / "agent.ps1")
        _file(tmp_path / "agent")

        assert _launch("agent", ["--x"], _env(tmp_path)) == ["agent", "--x"]

    def test_the_current_directory_is_not_searched(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        here, elsewhere = tmp_path / "here", tmp_path / "elsewhere"
        _file(here / "agent.exe")
        elsewhere.mkdir()
        monkeypatch.chdir(here)

        assert _launch("agent", [], _env(elsewhere)) == ["agent"]

    def test_a_command_that_names_its_directory_is_looked_up_there_only(self, tmp_path: Path) -> None:
        own, on_path = tmp_path / "own", tmp_path / "on_path"
        shim = _file(own / "agent.cmd")
        _file(on_path / "agent.exe")

        assert _launch(str(own / "agent"), [], _env(on_path)) == [str(shim)]

    def test_a_command_with_its_extension_is_taken_as_written(self, tmp_path: Path) -> None:
        shim = _file(tmp_path / "agent.cmd")
        _file(tmp_path / "agent.cmd.exe")

        assert _launch("agent.cmd", [], _env(tmp_path)) == [str(shim)]

    def test_a_command_that_is_nowhere_is_left_for_the_spawn_to_name(self, tmp_path: Path) -> None:
        assert _launch("not-installed", ["--x"], _env(tmp_path)) == ["not-installed", "--x"]

    def test_the_environment_is_read_whatever_the_case_of_its_names(self, tmp_path: Path) -> None:
        shim = _file(tmp_path / "agent.bat")

        assert _launch("agent", [], {"Path": str(tmp_path), "PathExt": ".BAT"}) == [str(shim)]

    def test_a_quoted_entry_of_path_is_the_directory_inside_the_quotes(self, tmp_path: Path) -> None:
        shim = _file(tmp_path / "with space" / "agent.exe")

        assert _launch("agent", [], {"PATH": f'"{tmp_path / "with space"}"', "PATHEXT": _PATHEXT}) == [str(shim)]

    def test_a_directory_of_path_the_file_system_refuses_is_skipped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused, readable = tmp_path / "refused", tmp_path / "readable"
        _file(refused / "agent.exe")
        shim = _file(readable / "agent.cmd")
        refuse_lookups(monkeypatch, refused)

        assert _launch("agent", ["--x"], _env(refused, readable)) == [str(shim), "--x"]


class TestABatchFile:
    def test_started_with_arguments_cmd_exe_leaves_alone_it_is_started_as_itself(self, tmp_path: Path) -> None:
        batch = _file(tmp_path / "agent.cmd", "@echo off\r\n")

        assert _launch("agent", _SAFE, _env(tmp_path)) == [str(batch), *_SAFE]

    @pytest.mark.parametrize("char", list("&|<>^%\r\n"))
    def test_an_argument_cmd_exe_would_read_as_syntax_is_refused(self, tmp_path: Path, char: str) -> None:
        _file(tmp_path / "agent.cmd", "@echo off\r\n")

        with pytest.raises(LaunchRefusedError) as refusal:
            _launch("agent", ["--ok", f"secret{char}tail"], _env(tmp_path))

        assert repr(char) in str(refusal.value)
        assert "secret" not in str(refusal.value)  # the message names the character, never the argument it was in

    def test_the_refusal_says_which_file_and_what_to_do(self, tmp_path: Path) -> None:
        _file(tmp_path / "agent.bat", "@echo off\r\n")

        with pytest.raises(LaunchRefusedError) as refusal:
            _launch("agent", ["a&b", "c|d"], _env(tmp_path))

        assert str(refusal.value) == (
            "agent.bat is a batch file and cmd.exe would read '&', '|' in its path or arguments as part of the "
            "command line. Start the agent from its executable, or leave the character out."
        )

    def test_the_path_of_the_file_is_judged_like_an_argument(self, tmp_path: Path) -> None:
        _file(tmp_path / "R&D" / "agent.cmd", "@echo off\r\n")

        with pytest.raises(LaunchRefusedError, match="'&'"):
            _launch("agent", ["--ok"], _env(tmp_path / "R&D"))

    @pytest.mark.parametrize("args", [[], _SAFE])
    def test_launch_argv_ends_the_refused_start_as_an_error_that_is_not_retried(
        self, tmp_path: Path, args: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(windows_launch, "IS_WIN", True)
        _file(tmp_path / "agent.cmd", "@echo off\r\n")
        env = _env(tmp_path)

        assert launch_argv("agent", args, env) == [str(tmp_path / "agent.cmd"), *args]
        with pytest.raises(StartRefusedError) as refusal:
            launch_argv("agent", [*args, "x&y"], env)

        assert refusal.value.reason == "launch_unsafe"
        assert refusal.value.error.code is AcpErrorCode.PROCESS_CRASHED
        assert not refusal.value.error.retryable
        assert "batch file" in refusal.value.error.message


class TestAnNpmShim:
    @pytest.mark.parametrize("args", [_SAFE, _HOSTILE], ids=["plain", "hostile"])
    @pytest.mark.parametrize("layout", ["global", "local"])
    def test_runs_as_node_and_its_script_so_no_argument_is_read_by_cmd_exe(
        self, tmp_path: Path, layout: str, args: list[str]
    ) -> None:
        node = _file(tmp_path / "node.exe")
        if layout == "global":  # ``npm install -g``: the packages are below the directory of the shims
            bin_dir, script = tmp_path / "prefix", tmp_path / "prefix" / "node_modules" / "pkg" / "cli.js"
            target = "node_modules\\pkg\\cli.js"
        else:  # ``npm install``: the shims are in ``node_modules\.bin`` beside the packages
            bin_dir, script = (
                tmp_path / "project" / "node_modules" / ".bin",
                tmp_path / "project" / "node_modules" / "pkg" / "cli.js",
            )
            target = "..\\pkg\\cli.js"
        _npm_shim(bin_dir, "agent", target, script)

        assert _launch("agent", args, _env(bin_dir, tmp_path)) == [str(node), str(script), *args]

    def test_the_node_beside_the_shim_is_the_one_it_runs(self, tmp_path: Path) -> None:
        on_path = tmp_path / "on_path"
        _file(on_path / "node.exe")
        bin_dir = tmp_path / "prefix"
        beside = _file(bin_dir / "node.exe")
        _npm_shim(bin_dir, "agent", "node_modules\\pkg\\cli.js", bin_dir / "node_modules" / "pkg" / "cli.js")

        assert _launch("agent", [], _env(bin_dir, on_path))[0] == str(beside)

    def test_the_node_on_path_is_a_node_exe_even_when_a_node_js_comes_first(self, tmp_path: Path) -> None:
        scripts, programs = tmp_path / "scripts", tmp_path / "programs"
        _file(scripts / "node.js")
        node = _file(programs / "node.exe")
        bin_dir = tmp_path / "prefix"
        _npm_shim(bin_dir, "agent", "node_modules\\pkg\\cli.js", bin_dir / "node_modules" / "pkg" / "cli.js")

        assert _launch("agent", [], _env(bin_dir, scripts, programs, pathext=".COM;.EXE;.JS;.CMD"))[0] == str(node)

    def test_without_any_node_it_is_judged_as_the_batch_file_it_is(self, tmp_path: Path) -> None:
        bin_dir = tmp_path / "prefix"
        shim = _npm_shim(bin_dir, "agent", "node_modules\\pkg\\cli.js", bin_dir / "node_modules" / "pkg" / "cli.js")
        env = _env(bin_dir)

        assert _launch("agent", _SAFE, env) == [str(shim), *_SAFE]
        with pytest.raises(LaunchRefusedError):
            _launch("agent", ["a&b"], env)

    @pytest.mark.parametrize(
        "damage",
        [
            lambda text: text + "calc\r\n",
            lambda text: text.replace("SETLOCAL", "SETLOCAL ENABLEDELAYEDEXPANSION"),
            lambda text: text.replace('"%_prog%"  ', '"%_prog%" --inspect '),
            lambda text: text.replace("%*", "%* & calc"),
            lambda text: text.replace("%dp0%\\node_modules", "C:\\elsewhere\\node_modules"),
        ],
        ids=["extra-line", "extra-setting", "extra-flag", "extra-command", "other-root"],
    )
    def test_a_shim_that_is_not_exactly_what_npm_writes_is_a_batch_file(
        self, tmp_path: Path, damage: Callable[[str], str]
    ) -> None:
        bin_dir = tmp_path / "prefix"
        script = bin_dir / "node_modules" / "pkg" / "cli.js"
        shim = _npm_shim(bin_dir, "agent", "node_modules\\pkg\\cli.js", script)
        shim.write_text(damage(shim.read_text(encoding="utf-8")), encoding="utf-8", newline="")
        _file(tmp_path / "node.exe")

        assert _launch("agent", _SAFE, _env(bin_dir, tmp_path))[0] == str(shim)
        with pytest.raises(LaunchRefusedError):
            _launch("agent", ["a&b"], _env(bin_dir, tmp_path))

    def test_a_shim_whose_script_is_not_there_is_a_batch_file(self, tmp_path: Path) -> None:
        bin_dir = tmp_path / "prefix"
        shim = _file(bin_dir / "agent.cmd", _NODE_SHIM.replace("{target}", "node_modules\\gone\\cli.js"))
        _file(tmp_path / "node.exe")

        assert _launch("agent", _SAFE, _env(bin_dir, tmp_path))[0] == str(shim)
        with pytest.raises(LaunchRefusedError):
            _launch("agent", ["a&b"], _env(bin_dir, tmp_path))

    def test_a_script_the_file_system_refuses_makes_it_a_batch_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bin_dir = tmp_path / "prefix"
        script = bin_dir / "node_modules" / "pkg" / "cli.js"
        shim = _npm_shim(bin_dir, "agent", "node_modules\\pkg\\cli.js", script)
        _file(tmp_path / "node.exe")
        refuse_lookups(monkeypatch, script.parent)

        assert _launch("agent", _SAFE, _env(bin_dir, tmp_path))[0] == str(shim)

    def test_a_shim_the_file_system_refuses_to_read_is_a_batch_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bin_dir = tmp_path / "prefix"
        shim = _npm_shim(bin_dir, "agent", "node_modules\\pkg\\cli.js", bin_dir / "node_modules" / "pkg" / "cli.js")
        _file(tmp_path / "node.exe")
        read_text = Path.read_text

        def refuse_the_shim(path: Path, encoding: str | None = None, errors: str | None = None) -> str:
            if path == shim:
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
            return read_text(path, encoding, errors)

        monkeypatch.setattr(Path, "read_text", refuse_the_shim)

        assert _launch("agent", _SAFE, _env(bin_dir, tmp_path))[0] == str(shim)
        with pytest.raises(LaunchRefusedError):
            _launch("agent", ["a&b"], _env(bin_dir, tmp_path))

    def test_a_node_beside_the_shim_that_the_file_system_refuses_is_not_the_one_it_runs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bin_dir = tmp_path / "prefix"
        _npm_shim(bin_dir, "agent", "node_modules\\pkg\\cli.js", bin_dir / "node_modules" / "pkg" / "cli.js")
        beside = _file(bin_dir / "node.exe")
        on_path = _file(tmp_path / "node.exe")
        refuse_lookups(monkeypatch, beside)

        assert _launch("agent", [], _env(bin_dir, tmp_path))[0] == str(on_path)


class TestAnNpmShimOfANativeProgram:
    @pytest.mark.parametrize("args", [_SAFE, _HOSTILE], ids=["plain", "hostile"])
    @pytest.mark.parametrize("layout", ["global", "local"])
    def test_runs_the_program_as_it_is_with_no_node_and_no_cmd_exe(
        self, tmp_path: Path, layout: str, args: list[str]
    ) -> None:
        if layout == "global":
            bin_dir, program = tmp_path / "prefix", tmp_path / "prefix" / "node_modules" / "pkg" / "bin" / "agent.exe"
            target = "node_modules\\pkg\\bin\\agent.exe"
        else:
            bin_dir = tmp_path / "project" / "node_modules" / ".bin"
            program = tmp_path / "project" / "node_modules" / "@scope" / "pkg" / "bin" / "agent.exe"
            target = "..\\@scope\\pkg\\bin\\agent.exe"
        _npm_shim(bin_dir, "agent", target, program, _NATIVE_SHIM)

        assert _launch("agent", args, _env(bin_dir)) == [str(program), *args]

    @pytest.mark.parametrize(
        "damage",
        [
            lambda text: text + "calc\r\n",
            lambda text: text.replace("%*", "%* & calc"),
            lambda text: text.replace('"   %*', '" --flag %*'),
            lambda text: text.replace("SETLOCAL", "SETLOCAL ENABLEDELAYEDEXPANSION"),
            lambda text: text.replace("agent.exe", "agent.cmd"),
        ],
        ids=["extra-line", "extra-command", "extra-argument", "extra-setting", "not-an-executable"],
    )
    def test_a_shim_that_is_not_exactly_what_npm_writes_is_a_batch_file(
        self, tmp_path: Path, damage: Callable[[str], str]
    ) -> None:
        bin_dir = tmp_path / "prefix"
        program = bin_dir / "node_modules" / "pkg" / "agent.exe"
        shim = _npm_shim(bin_dir, "agent", "node_modules\\pkg\\agent.exe", program, _NATIVE_SHIM)
        _file(bin_dir / "node_modules" / "pkg" / "agent.cmd")
        shim.write_text(damage(shim.read_text(encoding="utf-8")), encoding="utf-8", newline="")

        assert _launch("agent", _SAFE, _env(bin_dir))[0] == str(shim)
        with pytest.raises(LaunchRefusedError):
            _launch("agent", ["a&b"], _env(bin_dir))

    def test_a_shim_whose_program_is_not_there_is_a_batch_file(self, tmp_path: Path) -> None:
        bin_dir = tmp_path / "prefix"
        shim = _file(bin_dir / "agent.cmd", _NATIVE_SHIM.replace("{target}", "node_modules\\gone\\agent.exe"))

        assert _launch("agent", _SAFE, _env(bin_dir))[0] == str(shim)
        with pytest.raises(LaunchRefusedError):
            _launch("agent", ["a&b"], _env(bin_dir))
