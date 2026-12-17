"""The extra folders of a turn reach a CLI the way it wants them: Claude takes one ``--add-dir`` per folder."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.runtime.cli.runtime import CliRuntime
from myrm_agent_harness.toolkits.acp.status_updates import ROOTS_NOT_ATTACHED_STATUS
from myrm_agent_harness.toolkits.acp.types import RuntimeConfig, RuntimeEvent, RuntimeEventType

from ._fakes import FakeCli, make_runtime, statuses_of, types_of

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the CLI stand-ins are POSIX shebang scripts")


def _argv(fake_cli: FakeCli, name: str, index: int = 0) -> list[str]:
    argv = fake_cli.calls(name)[index]["argv"]
    assert isinstance(argv, list)
    return argv


def _added(argv: list[str]) -> list[str]:
    return [arg for arg in argv if arg.startswith("--add-dir")]


async def _turn(runtime: CliRuntime, prompt: str, roots: list[str] | None, session: str = "s1") -> list[RuntimeEvent]:
    return [event async for event in runtime.run_turn(prompt, session, roots=roots)]


class TestCapability:
    def test_claude_takes_roots_and_other_clis_do_not(self) -> None:
        def supports(command: str) -> bool:
            return CliRuntime(
                "t", RuntimeConfig(backend_type="cli", command=command), workspace="/tmp/ws"
            ).capabilities.supports_roots

        assert supports("claude") is True
        assert supports("gemini") is False
        assert supports("/opt/custom/agent") is False


class TestClaude:
    @pytest.mark.asyncio
    async def test_every_folder_is_added_in_the_order_given_and_the_prompt_stays_on_stdin(
        self, fake_cli: FakeCli, tmp_path: Path
    ) -> None:
        spaced = tmp_path / "Application Support"
        other = tmp_path / "other"
        runtime = make_runtime(fake_cli, "claude")

        events = await _turn(runtime, "work in both", [str(spaced), str(other)])

        argv = _argv(fake_cli, "claude")
        assert _added(argv) == [f"--add-dir={spaced}", f"--add-dir={other}"]
        assert str(fake_cli.calls("claude")[0]["prompt"]).strip() == "work in both"
        assert RuntimeEventType.DONE in types_of(events)
        assert ROOTS_NOT_ATTACHED_STATUS not in statuses_of(events)

    @pytest.mark.asyncio
    async def test_a_turn_without_folders_adds_none(self, fake_cli: FakeCli) -> None:
        runtime = make_runtime(fake_cli, "claude")

        await _turn(runtime, "plain", None)
        await _turn(runtime, "again", [])

        assert [_added(_argv(fake_cli, "claude", index)) for index in range(2)] == [[], []]

    @pytest.mark.asyncio
    async def test_a_resumed_turn_names_its_folders_again(self, fake_cli: FakeCli, tmp_path: Path) -> None:
        runtime = make_runtime(fake_cli, "claude")

        await _turn(runtime, "first", [str(tmp_path / "a")])
        await _turn(runtime, "second", [str(tmp_path / "a"), str(tmp_path / "b")])

        first, second = _argv(fake_cli, "claude", 0), _argv(fake_cli, "claude", 1)
        assert _added(first) == [f"--add-dir={tmp_path / 'a'}"]
        assert _added(second) == [f"--add-dir={tmp_path / 'a'}", f"--add-dir={tmp_path / 'b'}"]
        assert "--resume" in second

    @pytest.mark.asyncio
    async def test_a_folder_the_host_stopped_naming_is_not_carried_into_the_next_turn(
        self, fake_cli: FakeCli, tmp_path: Path
    ) -> None:
        runtime = make_runtime(fake_cli, "claude")

        await _turn(runtime, "first", [str(tmp_path / "a")])
        await _turn(runtime, "second", None)

        assert _added(_argv(fake_cli, "claude", 1)) == []


class TestUnsupportedCli:
    @pytest.mark.asyncio
    async def test_folders_for_a_cli_that_cannot_take_them_are_ignored_with_a_warning_and_a_notice(
        self, fake_cli: FakeCli, caplog: pytest.LogCaptureFixture
    ) -> None:
        runtime = make_runtime(fake_cli, "gemini", args=[])

        with caplog.at_level("WARNING", logger="myrm_agent_harness.toolkits.acp.runtime.cli.runtime"):
            events = await _turn(runtime, "work", ["/a", "/b"])

        argv = _argv(fake_cli, "gemini")
        assert _added(argv) == [] and "/a" not in argv and "/b" not in argv
        assert RuntimeEventType.DONE in types_of(events)
        notice = next(e for e in events if e.data.get("status") == ROOTS_NOT_ATTACHED_STATUS)
        assert notice.data["roots"] == 2
        assert any("cli_runtime_roots_ignored" in r.message and "roots=2" in r.message for r in caplog.records)
