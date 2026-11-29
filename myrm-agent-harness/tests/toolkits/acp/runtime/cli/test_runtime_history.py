"""A CLI turn that starts a conversation is given the earlier messages of the chat; a turn that continues one is not."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from myrm_agent_harness.toolkits.acp.context_brief import BriefTurn
from myrm_agent_harness.toolkits.acp.runtime.cli.runtime import CliRuntime
from myrm_agent_harness.toolkits.acp.types import CliSessionRecord, RuntimeEvent, RuntimeEventType
from tests.support.fake_secrets import openai_style_key
from tests.toolkits.acp._stores import RecordingStore

from ._fakes import FakeCli, make_runtime, statuses_of, types_of

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the CLI stand-ins are POSIX shebang scripts")

_EARLIER = (BriefTurn("user", "my name is Ada"), BriefTurn("assistant", "Nice to meet you, Ada"))
_UNKNOWN_SESSION = "99999999-0000-4000-8000-000000000000"


class Earlier:
    """A history provider that counts how often the runtime asked it."""

    def __init__(self, turns: Sequence[BriefTurn] = _EARLIER) -> None:
        self.turns = turns
        self.asked = 0

    def __call__(self) -> Sequence[BriefTurn]:
        self.asked += 1
        return self.turns


def _prompt_of(fake_cli: FakeCli, index: int = 0, name: str = "claude") -> str:
    """What the CLI received as its prompt (stdin without the line break that ends it, or the last argument)."""
    return str(fake_cli.calls(name)[index]["prompt"]).removesuffix("\n")


def _is_briefed(prompt: str, original: str) -> bool:
    return prompt.startswith("<conversation_history") and prompt.endswith(f"\n\n{original}")


async def _turn(
    runtime: CliRuntime,
    prompt: str,
    history: Earlier | None = None,
    *,
    images: list[str] | None = None,
) -> list[RuntimeEvent]:
    return [event async for event in runtime.run_turn(prompt, "s1", images=images, history=history)]


def _png(path: Path) -> Path:
    path.write_bytes(b"\x89PNG\r\n\x1a\npixels")
    return path


class TestAConversationThatStartsFresh:
    async def test_the_record_stands_in_front_of_the_prompt_and_the_turn_says_so(self, fake_cli: FakeCli) -> None:
        earlier = Earlier()

        events = await _turn(make_runtime(fake_cli), "what is my name?", earlier)

        prompt = _prompt_of(fake_cli)
        assert _is_briefed(prompt, "what is my name?")
        assert "my name is Ada" in prompt and "Nice to meet you, Ada" in prompt
        assert earlier.asked == 1
        assert statuses_of(events) == ["starting", "history_relayed"]
        (relayed,) = (e for e in events if e.data.get("status") == "history_relayed")
        assert relayed.data["turns"] == 2
        assert types_of(events)[-1] is RuntimeEventType.DONE

    async def test_a_turn_that_continues_the_conversation_is_not_asked_for_anything(self, fake_cli: FakeCli) -> None:
        runtime = make_runtime(fake_cli)
        earlier = Earlier()

        await _turn(runtime, "first", earlier)
        events = await _turn(runtime, "second", earlier)

        assert earlier.asked == 1
        assert _prompt_of(fake_cli, 1) == "second"
        assert fake_cli.resume_args()[1] is not None
        assert "history_relayed" not in statuses_of(events)

    async def test_a_conversation_the_cli_no_longer_knows_is_restarted_with_the_record(
        self, fake_cli: FakeCli, tmp_path: Path
    ) -> None:
        work = tmp_path / "work"
        work.mkdir()
        store = RecordingStore()
        store.records["s1"] = CliSessionRecord(_UNKNOWN_SESSION, str(work))
        earlier = Earlier()

        events = await _turn(make_runtime(fake_cli, "claude", store=store, workspace=str(work)), "hello again", earlier)

        # The resume the CLI rejected carried the prompt alone; the restart carries the record.
        assert _prompt_of(fake_cli, 0) == "hello again"
        assert _is_briefed(_prompt_of(fake_cli, 1), "hello again")
        assert earlier.asked == 1
        assert statuses_of(events) == ["starting", "session_expired", "history_relayed"]

    async def test_a_conversation_recorded_for_another_folder_starts_over_with_the_record(
        self, fake_cli: FakeCli, tmp_path: Path
    ) -> None:
        store = RecordingStore()
        store.records["s1"] = CliSessionRecord(_UNKNOWN_SESSION, str(tmp_path / "elsewhere"))

        events = await _turn(make_runtime(fake_cli, "claude", store=store), "carry on", Earlier())

        assert len(fake_cli.calls()) == 1
        assert _is_briefed(_prompt_of(fake_cli), "carry on")
        assert statuses_of(events) == ["starting", "session_workspace_changed", "history_relayed"]

    async def test_a_session_the_host_pinned_in_the_arguments_is_left_as_the_host_chose(
        self, fake_cli: FakeCli
    ) -> None:
        args = ["-p", "--output-format", "stream-json", "--resume", _UNKNOWN_SESSION]
        earlier = Earlier()

        await _turn(make_runtime(fake_cli, "claude", args=args), "go", earlier)

        assert earlier.asked == 0
        assert _prompt_of(fake_cli) == "go"

    async def test_a_cli_that_cannot_continue_a_conversation_gets_the_record_with_every_turn_it_is_asked_for(
        self, fake_cli: FakeCli
    ) -> None:
        runtime = make_runtime(fake_cli, "other")
        earlier = Earlier()

        await _turn(runtime, "one", earlier)
        await _turn(runtime, "two", earlier)

        assert earlier.asked == 2
        assert _is_briefed(_prompt_of(fake_cli, 0, "other"), "one")
        assert _is_briefed(_prompt_of(fake_cli, 1, "other"), "two")


class TestTheRecordAndTheImages:
    async def test_they_travel_in_one_message_with_the_input_format_set_once(
        self, fake_cli: FakeCli, tmp_path: Path
    ) -> None:
        image = _png(tmp_path / "a.png")

        await _turn(make_runtime(fake_cli), "what is this?", Earlier(), images=[str(image)])

        content = json.loads(_prompt_of(fake_cli))["message"]["content"]
        assert [block["type"] for block in content] == ["image", "text"]
        assert _is_briefed(content[1]["text"], "what is this?")
        argv = fake_cli.calls()[0]["argv"]
        assert isinstance(argv, list) and argv.count("--input-format") == 1

    async def test_a_restart_after_a_rejected_resume_sends_the_images_again_with_the_record(
        self, fake_cli: FakeCli, tmp_path: Path
    ) -> None:
        work = tmp_path / "work"
        work.mkdir()
        image = _png(tmp_path / "a.png")
        store = RecordingStore()
        store.records["s1"] = CliSessionRecord(_UNKNOWN_SESSION, str(work))
        runtime = make_runtime(fake_cli, "claude", store=store, workspace=str(work))

        await _turn(runtime, "look", Earlier(), images=[str(image)])

        resumed, restarted = (json.loads(_prompt_of(fake_cli, index))["message"]["content"] for index in (0, 1))
        assert [block["type"] for block in resumed] == ["image", "text"]
        assert resumed[1]["text"] == "look"
        assert [block["type"] for block in restarted] == ["image", "text"]
        assert resumed[0] == restarted[0]
        assert _is_briefed(restarted[1]["text"], "look")
        argv = fake_cli.calls()[0]["argv"]
        assert isinstance(argv, list) and argv.index("--input-format") < argv.index("--resume")


class TestWhenThereIsNothingToRelay:
    async def test_a_provider_that_fails_costs_the_turn_its_record_and_never_the_turn(self, fake_cli: FakeCli) -> None:
        def broken() -> Sequence[BriefTurn]:
            raise RuntimeError("the history store is down")

        events = [event async for event in make_runtime(fake_cli).run_turn("go", "s1", history=broken)]

        assert _prompt_of(fake_cli) == "go"
        assert types_of(events)[-1] is RuntimeEventType.DONE
        assert "history_relayed" not in statuses_of(events)

    async def test_nothing_earlier_means_no_record_and_no_notice(self, fake_cli: FakeCli) -> None:
        events = await _turn(make_runtime(fake_cli), "go", Earlier(()))

        assert _prompt_of(fake_cli) == "go"
        assert statuses_of(events) == ["starting"]

    async def test_a_zero_budget_turns_the_relay_off_without_asking_the_provider(self, fake_cli: FakeCli) -> None:
        earlier = Earlier()

        await _turn(make_runtime(fake_cli, history_token_budget=0), "go", earlier)

        assert earlier.asked == 0
        assert _prompt_of(fake_cli) == "go"


async def test_a_secret_in_an_earlier_message_never_reaches_the_cli_process(fake_cli: FakeCli) -> None:
    key = openai_style_key("proj-" + "a1B2c3D4e5" * 4)
    earlier = Earlier([BriefTurn("user", f"my key is {key}"), BriefTurn("assistant", "I will not repeat it")])

    await _turn(make_runtime(fake_cli), "go", earlier)

    prompt = _prompt_of(fake_cli)
    assert _is_briefed(prompt, "go")
    assert "a1B2c3D4e5" not in prompt
    assert "my key is" in prompt
