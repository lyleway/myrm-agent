"""What a user has to be told when a CLI turn fails: a missing or rejected login, a CLI that is not installed.

Each scenario replays the frames the real binary prints (claude 2.1.x) through ``CliRuntime``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime import windows_launch
from myrm_agent_harness.toolkits.acp.runtime.cli.runtime import CliRuntime
from myrm_agent_harness.toolkits.acp.types import AcpErrorCode, RuntimeConfig, RuntimeEventType
from tests.toolkits.acp._events import error_of
from tests.toolkits.acp._stores import RecordingStore

from ._fakes import FakeCli, errors_of, make_runtime, run_turn, statuses_of, text_of, types_of

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the CLI stand-ins are POSIX shebang scripts")


class TestLogin:
    @pytest.mark.asyncio
    async def test_claude_without_a_login_is_one_auth_error_with_the_cli_own_words(self, fake_cli: FakeCli) -> None:
        fake_cli.set_scenario({"text": "", "fail": "not_logged_in"})

        events = await run_turn(make_runtime(fake_cli))

        errors = errors_of(events)
        assert [error_of(e).code for e in errors] == [AcpErrorCode.AUTH_FAILED]
        assert error_of(errors[0]).message == "Not logged in \u00b7 Please run /login"
        assert error_of(errors[0]).retryable is False
        assert text_of(events) == ""
        assert RuntimeEventType.DONE not in types_of(events)


class TestErrorLines:
    @pytest.mark.asyncio
    async def test_a_turn_that_recovers_from_retries_is_not_a_failed_turn(self, fake_cli: FakeCli) -> None:
        fake_cli.set_scenario({"error_notices": 3, "text": "all good"})

        events = await run_turn(make_runtime(fake_cli, "my-agent"))

        assert not errors_of(events)
        assert text_of(events) == "all good"
        assert types_of(events)[-1] is RuntimeEventType.DONE

    @pytest.mark.asyncio
    async def test_an_error_line_followed_by_a_failing_exit_names_the_cause_of_the_crash(
        self, fake_cli: FakeCli
    ) -> None:
        fake_cli.set_scenario({"fail": "error_line_only", "stderr": "Reading additional input from stdin..."})

        events = await run_turn(make_runtime(fake_cli, "my-agent"))

        errors = errors_of(events)
        assert [error_of(e).code for e in errors] == [AcpErrorCode.PROCESS_CRASHED]
        assert error_of(errors[0]).message == "CLI process exited with code 1: model not supported"


class TestLaunch:
    @pytest.mark.asyncio
    async def test_a_cli_that_is_not_installed_is_one_backend_not_found_error(self, tmp_path: Path) -> None:
        command = str(tmp_path / "not-installed")
        runtime = CliRuntime("t", RuntimeConfig(backend_type="cli", command=command), workspace=str(tmp_path))

        events = await run_turn(runtime)

        errors = errors_of(events)
        assert [error_of(e).code for e in errors] == [AcpErrorCode.BACKEND_NOT_FOUND]
        assert error_of(errors[0]).message == f"CLI executable not found: {command}"
        assert types_of(events)[-1] is RuntimeEventType.ERROR

    @pytest.mark.asyncio
    async def test_a_batch_file_that_would_read_the_prompt_as_commands_is_refused_with_its_reason(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(windows_launch, "IS_WIN", True)
        agent = tmp_path / "agent.cmd"
        agent.write_text("@echo off\r\n", encoding="utf-8")
        runtime = CliRuntime("t", RuntimeConfig(backend_type="cli", command=str(agent)), workspace=str(tmp_path))

        events = await run_turn(runtime, prompt="hi & echo pwned > pwned.txt")

        (error,) = [error_of(e) for e in errors_of(events)]
        assert error.code is AcpErrorCode.PROCESS_CRASHED
        assert error.retryable is False
        assert error.message.startswith("agent.cmd is a batch file and cmd.exe would read '&', '>'")
        assert types_of(events)[-1] is RuntimeEventType.ERROR
        assert not (tmp_path / "pwned.txt").exists()

    @pytest.mark.asyncio
    async def test_a_missing_working_directory_is_not_taken_for_a_missing_cli(
        self, fake_cli: FakeCli, tmp_path: Path
    ) -> None:
        runtime = make_runtime(fake_cli, workspace=str(tmp_path / "gone"))

        events = await run_turn(runtime)

        errors = errors_of(events)
        assert [error_of(e).code for e in errors] == [AcpErrorCode.UNKNOWN]
        assert "FileNotFoundError" in error_of(errors[0]).message

    @pytest.mark.asyncio
    async def test_a_cli_removed_between_turns_fails_once_and_is_not_retried_as_a_new_session(
        self, fake_cli: FakeCli
    ) -> None:
        runtime = make_runtime(fake_cli, store=RecordingStore())
        await run_turn(runtime)
        fake_cli.command().unlink()

        events = await run_turn(runtime)

        assert [error_of(e).code for e in errors_of(events)] == [AcpErrorCode.BACKEND_NOT_FOUND]
        assert statuses_of(events) == ["starting"]
