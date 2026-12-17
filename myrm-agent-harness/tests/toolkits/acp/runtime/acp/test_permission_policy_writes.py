"""How a ``safe`` turn's file writes are allowed, remembered and reported when the host never approved them."""

from __future__ import annotations

from pathlib import Path

import pytest
from acp.schema import (
    ToolCallLocation,
    ToolCallUpdate,
)

from tests.toolkits.acp.runtime.acp._permission_support import _ALL_OPTIONS, _Broker, _call, _policy


class TestFileWrites:
    async def test_a_file_a_person_allowed_to_edit_may_then_be_written_without_asking_again(
        self, tmp_path: Path
    ) -> None:
        broker = _Broker()
        policy = _policy(tmp_path, broker=broker)
        await policy.answer(_call("edit", locations=[ToolCallLocation(path="a.txt")]), _ALL_OPTIONS)

        assert await policy.allows_write(str((tmp_path / "a.txt").resolve())) is True
        assert len(broker.asked) == 1

    @pytest.mark.parametrize("kind", ["delete", "move"])
    async def test_deleting_or_moving_a_file_allows_the_files_it_names_too(self, tmp_path: Path, kind: str) -> None:
        broker = _Broker()
        policy = _policy(tmp_path, broker=broker)
        await policy.answer(_call(kind, locations=[ToolCallLocation(path="a.txt")]), _ALL_OPTIONS)

        assert await policy.allows_write(str((tmp_path / "a.txt").resolve())) is True
        assert len(broker.asked) == 1

    async def test_running_a_command_does_not_allow_writing_the_files_it_mentions(self, tmp_path: Path) -> None:
        broker = _Broker()
        policy = _policy(tmp_path, broker=broker)
        await policy.answer(_call("execute", locations=[ToolCallLocation(path="a.txt")]), _ALL_OPTIONS)

        await policy.allows_write(str((tmp_path / "a.txt").resolve()))

        assert len(broker.asked) == 2

    async def test_a_refused_edit_allows_nothing(self, tmp_path: Path) -> None:
        broker = _Broker(allowed=False)
        policy = _policy(tmp_path, broker=broker)
        await policy.answer(_call("edit", locations=[ToolCallLocation(path="a.txt")]), _ALL_OPTIONS)

        assert await policy.allows_write(str((tmp_path / "a.txt").resolve())) is False

    async def test_a_write_nobody_was_asked_about_is_put_to_the_broker_as_an_edit_of_that_file(
        self, tmp_path: Path
    ) -> None:
        broker = _Broker()
        policy = _policy(tmp_path, broker=broker)
        path = str((tmp_path / "b.txt").resolve())

        assert await policy.allows_write(path) is True
        assert await policy.allows_write(path) is True

        (request,) = broker.asked  # allowed once, remembered for the turn
        assert (request.tool_name, request.kind, request.paths, request.session_id) == (
            "write_text_file",
            "edit",
            (path,),
            "chat-1",
        )

    async def test_a_refused_write_is_asked_about_again_next_time(self, tmp_path: Path) -> None:
        broker = _Broker(allowed=False)
        policy = _policy(tmp_path, broker=broker)
        path = str((tmp_path / "b.txt").resolve())

        assert await policy.allows_write(path) is False
        assert await policy.allows_write(path) is False

        assert len(broker.asked) == 2

    async def test_allow_all_writes_without_asking(self, tmp_path: Path) -> None:
        broker = _Broker(allowed=False)

        assert await _policy(tmp_path, "allow_all", broker).allows_write(str(tmp_path / "x")) is True
        assert broker.asked == []

    async def test_a_new_turn_starts_with_no_file_allowed(self, tmp_path: Path) -> None:
        broker = _Broker()
        policy = _policy(tmp_path, broker=broker)
        path = str((tmp_path / "b.txt").resolve())
        assert await policy.allows_write(path) is True

        policy.begin_turn(_Broker(allowed=False), "chat-2")

        assert await policy.allows_write(path) is False


class TestUnapprovedWrites:
    """A write a ``safe`` turn completed without the host's allowing it: reported, and the turn goes on."""

    async def test_a_write_the_host_never_asked_about_is_unapproved(self, tmp_path: Path) -> None:
        assert _policy(tmp_path).unapproved_write(_call("edit")) is True

    async def test_a_write_the_host_refused_is_unapproved_when_it_completes_anyway(self, tmp_path: Path) -> None:
        policy = _policy(tmp_path, broker=_Broker(allowed=False))
        await policy.answer(_call("edit"), _ALL_OPTIONS)

        assert policy.unapproved_write(_call("edit")) is True

    async def test_a_write_the_host_allowed_is_approved(self, tmp_path: Path) -> None:
        policy = _policy(tmp_path, broker=_Broker())
        await policy.answer(_call("edit"), _ALL_OPTIONS)

        assert policy.unapproved_write(_call("edit")) is False

    async def test_a_write_to_a_file_the_host_allowed_under_another_call_is_approved(self, tmp_path: Path) -> None:
        policy = _policy(tmp_path, broker=_Broker())
        target = [ToolCallLocation(path=str(tmp_path / "a.txt"))]
        await policy.answer(_call("edit", locations=target), _ALL_OPTIONS)

        again = ToolCallUpdate(tool_call_id="call-2", kind="edit", locations=target)
        assert policy.unapproved_write(again) is False

    async def test_a_write_under_a_read_only_server_is_approved_whatever_kind_the_server_says(
        self, tmp_path: Path
    ) -> None:
        policy = _policy(tmp_path)
        policy.begin_turn(None, "chat-1", read_only_servers=["docs"])
        call = ToolCallUpdate.model_validate(
            {"toolCallId": "m1", "kind": "edit", "_meta": {"gemini-cli": {"mcp": {"server_name": "docs"}}}}
        )
        await policy.answer(call, _ALL_OPTIONS)

        assert policy.unapproved_write(call) is False

    async def test_a_read_a_command_or_an_unstated_kind_is_never_an_unapproved_write(self, tmp_path: Path) -> None:
        policy = _policy(tmp_path)

        assert [policy.unapproved_write(_call(kind)) for kind in ("read", "execute", None)] == [False, False, False]

    async def test_a_write_is_never_unapproved_in_allow_all(self, tmp_path: Path) -> None:
        assert _policy(tmp_path, "allow_all").unapproved_write(_call("edit")) is False

    async def test_a_new_turn_approves_nothing_of_the_last(self, tmp_path: Path) -> None:
        policy = _policy(tmp_path, broker=_Broker())
        await policy.answer(_call("edit"), _ALL_OPTIONS)

        policy.begin_turn(None, "chat-2")

        assert policy.unapproved_write(_call("edit")) is True
