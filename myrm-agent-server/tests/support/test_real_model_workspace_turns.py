"""How a real-model test turn goes out (entry and attached files) and gets past the approvals a model asks for: each one is answered once, and only the approvals still pending are answered."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import pytest
from fastapi.testclient import TestClient

from tests.support import real_model_workspace_turns as turns
from tests.support.real_model_workspace_turns import perform_agent_stream

Events = list[dict[str, object]]

_APPROVAL: Events = [{"type": "tool_approval_request"}, {"type": "message_end"}]


def _said(text: str) -> Events:
    return [{"type": "message", "data": text}, {"type": "message_end"}]


class _Server:
    """Answers each request of a turn with the next scripted stream, and keeps the requests the test client sent."""

    def __init__(self, streams: list[Events]) -> None:
        self._streams = iter(streams)
        self.requests: list[dict[str, object]] = []

    def stream(self, client: TestClient, request_data: dict[str, object]) -> Events:
        self.requests.append(request_data)
        return next(self._streams)


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[[list[Events]], _Server]:
    def install(streams: list[Events]) -> _Server:
        server = _Server(streams)
        monkeypatch.setattr(turns, "stream_turn", server.stream)
        return server

    return install


def _run(model_selection: dict[str, object] | None = None, agent_id: str | None = None) -> tuple[str, Events, int]:
    return perform_agent_stream(
        cast(TestClient, None), "question", "chat-1", model_selection=model_selection or {"model": "m"}, agent_id=agent_id
    )


class TestATurnWithoutApprovals:
    def test_is_one_request_and_its_answer(self, serve: Callable[[list[Events]], _Server]) -> None:
        server = serve([_said("hello")])

        answer, collected, tool_calls = _run()

        assert len(server.requests) == 1
        assert "resumeValue" not in server.requests[0]
        assert answer == "hello"
        assert collected == _said("hello")
        assert tool_calls == 0

    def test_runs_on_the_default_agent_unless_a_profile_is_named(self, serve: Callable[[list[Events]], _Server]) -> None:
        server = serve([_said("hello")])

        _run()

        assert "agentId" not in server.requests[0]

    def test_counts_the_tool_calls_of_the_stream(self, serve: Callable[[list[Events]], _Server]) -> None:
        serve([[{"type": "tasks_steps", "tool_name": "bash"}, {"type": "tasks_steps"}, *_said("done")]])

        _, _, tool_calls = _run()

        assert tool_calls == 1


class TestTheEntryOfATurn:
    def test_is_the_agent_entry_without_files_unless_told_otherwise(self, serve: Callable[[list[Events]], _Server]) -> None:
        server = serve([_said("hello")])

        _run()

        assert server.requests[0]["actionMode"] == "agent"
        assert "uploadedFileIds" not in server.requests[0]

    def test_can_be_the_fast_entry_with_files_and_its_resume_keeps_both(self, serve: Callable[[list[Events]], _Server]) -> None:
        server = serve([_APPROVAL, _said("ok")])

        perform_agent_stream(
            cast(TestClient, None),
            "question",
            "chat-1",
            model_selection={"model": "m"},
            action_mode="fast",
            uploaded_file_ids=["file-1", "file-2"],
        )

        assert [(request["actionMode"], request["uploadedFileIds"]) for request in server.requests] == [
            ("fast", ["file-1", "file-2"])
        ] * 2


class TestAnApprovalTheModelAsksFor:
    def test_is_answered_by_one_resume_and_the_answer_is_what_follows_it(self, serve: Callable[[list[Events]], _Server]) -> None:
        """The stopped turn's approval event stays in everything collected; it must not make the turn look stopped again after it was answered."""
        server = serve([_APPROVAL, _said("after the approval")])

        answer, collected, _ = _run()

        assert len(server.requests) == 2
        assert answer == "after the approval"
        assert collected == [*_APPROVAL, *_said("after the approval")]

    def test_resume_is_what_the_ui_sends_under_the_id_of_the_turn_it_continues(
        self, serve: Callable[[list[Events]], _Server]
    ) -> None:
        server = serve([_APPROVAL, _said("ok")])

        _run({"model": "m"})

        first, resume = server.requests
        assert resume["messageId"] == first["messageId"]
        assert resume["query"] == ""
        assert resume["resumeValue"] == {"decisions": [{"type": "approve", "extensions": {"allowAlways": True}}]}
        for key in ("chatId", "modelSelection", "actionMode"):
            assert resume[key] == first[key]

    def test_resume_stays_on_the_agent_profile_the_turn_named(self, serve: Callable[[list[Events]], _Server]) -> None:
        server = serve([_APPROVAL, _said("ok")])

        _run(agent_id="agent-7")

        assert [request["agentId"] for request in server.requests] == ["agent-7", "agent-7"]

    def test_a_second_approval_after_the_first_is_answered_too(self, serve: Callable[[list[Events]], _Server]) -> None:
        server = serve([_APPROVAL, _APPROVAL, _said("finally")])

        answer, _, _ = _run()

        assert len(server.requests) == 3
        assert answer == "finally"
        assert len({request["messageId"] for request in server.requests}) == 1

    def test_that_never_stops_asking_fails_instead_of_passing_unanswered(self, serve: Callable[[list[Events]], _Server]) -> None:
        server = serve([_APPROVAL] * (turns._MAX_APPROVAL_ROUNDS + 1))

        with pytest.raises(AssertionError, match="still waiting for an approval"):
            _run()

        assert len(server.requests) == turns._MAX_APPROVAL_ROUNDS + 1


class _StreamedResponse:
    status_code = 200

    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    def __enter__(self) -> _StreamedResponse:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def iter_lines(self) -> list[str]:
        return self._lines


class _Client:
    """A test client that answers a stream with the given SSE lines and a POST with the given reply."""

    def __init__(self, lines: list[str] | None = None, status_code: int = 200, body: dict[str, object] | None = None) -> None:
        self._lines = lines or []
        self._reply = _Reply(status_code, body or {})
        self.posted: list[tuple[str, dict[str, object]]] = []

    def stream(self, method: str, url: str, *, json: dict[str, object], timeout: float) -> _StreamedResponse:
        return _StreamedResponse(self._lines)

    def post(self, url: str, *, json: dict[str, object]) -> _Reply:
        self.posted.append((url, json))
        return self._reply


class _Reply:
    def __init__(self, status_code: int, body: dict[str, object]) -> None:
        self.status_code = status_code
        self.text = str(body)
        self._body = body

    def json(self) -> dict[str, object]:
        return self._body


class TestAStreamedTurn:
    def test_gathers_each_event_line_and_stops_at_the_end_marker(self) -> None:
        client = _Client(['data: {"type": "message", "data": "a"}', "event: ping", "data: [DONE]", 'data: {"type": "late"}'])

        assert turns.stream_turn(cast(TestClient, client), {}) == [{"type": "message", "data": "a"}]

    def test_skips_a_line_that_is_not_an_event_object(self) -> None:
        client = _Client(["data: {broken", "data: [1, 2]", 'data: {"type": "kept"}'])

        assert turns.stream_turn(cast(TestClient, client), {}) == [{"type": "kept"}]

    def test_puts_each_event_into_the_list_it_is_given_for_a_reader_on_another_thread(self) -> None:
        seen: list[dict[str, object]] = []
        client = _Client(['data: {"type": "one"}', 'data: {"type": "two"}'])

        returned = turns.stream_turn(cast(TestClient, client), {}, into=seen)

        assert returned is seen
        assert seen == [{"type": "one"}, {"type": "two"}]


class TestHoldsWithin:
    def test_is_true_as_soon_as_the_condition_is(self) -> None:
        asked: list[bool] = []

        def condition() -> bool:
            asked.append(True)
            return len(asked) == 2

        assert turns.holds_within(condition, 30.0)
        assert len(asked) == 2

    def test_asks_once_more_at_the_end_and_is_false_when_it_never_came_true(self) -> None:
        asked: list[bool] = []

        def never() -> bool:
            asked.append(False)
            return False

        assert not turns.holds_within(never, 0.0)
        assert asked == [False]


class TestAnAgentThatNeedsNoApproval:
    def test_is_created_with_the_prompt_the_tools_and_yolo_mode_and_its_id_is_returned(self) -> None:
        client = _Client(body={"data": {"id": "agent-1"}})

        agent_id = turns.create_yolo_agent(
            cast(TestClient, client), name="Probe", system_prompt="do it", enabled_builtin_tools=("a", "b")
        )

        assert agent_id == "agent-1"
        url, payload = client.posted[0]
        assert url == "/api/agents"
        assert str(payload["name"]).startswith("Probe ")
        assert payload["system_prompt"] == "do it"
        assert payload["enabled_builtin_tools"] == ["a", "b"]
        assert cast(dict[str, object], payload["security_overrides"])["yoloModeEnabled"] is True

    def test_gets_a_different_name_each_time(self) -> None:
        client = _Client(body={"id": "agent-1"})

        for _ in range(2):
            turns.create_yolo_agent(cast(TestClient, client), name="Probe", system_prompt="p", enabled_builtin_tools=())

        assert client.posted[0][1]["name"] != client.posted[1][1]["name"]

    def test_has_its_id_read_from_an_unwrapped_body_too(self) -> None:
        client = _Client(body={"id": "agent-2"})

        assert (
            turns.create_yolo_agent(cast(TestClient, client), name="n", system_prompt="p", enabled_builtin_tools=()) == "agent-2"
        )

    def test_is_not_taken_for_created_when_the_server_refuses_or_names_no_id(self) -> None:
        with pytest.raises(AssertionError):
            turns.create_yolo_agent(
                cast(TestClient, _Client(status_code=422)), name="n", system_prompt="p", enabled_builtin_tools=()
            )
        with pytest.raises(AssertionError):
            turns.create_yolo_agent(
                cast(TestClient, _Client(body={"data": {}})), name="n", system_prompt="p", enabled_builtin_tools=()
            )


def _call(call_id: str, name: str, arguments: str) -> dict[str, object]:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def _issued(*calls: dict[str, object]) -> dict[str, object]:
    return {"role": "assistant", "tool_calls": list(calls)}


class TestTheCallsAModelMade:
    def test_are_read_by_tool_in_the_order_they_were_made(self) -> None:
        requests = [
            [_issued(_call("1", "tool_a", '{"x": 1}'), _call("2", "tool_b", '{"y": 2}'))],
            [_issued(_call("3", "tool_a", '{"x": 3}'))],
        ]

        assert turns.tool_call_arguments(requests, "tool_a") == [{"x": 1}, {"x": 3}]
        assert turns.tool_call_arguments(requests, "tool_b") == [{"y": 2}]
        assert turns.tool_call_arguments(requests, "tool_c") == []

    def test_are_listed_once_however_many_later_requests_repeat_them(self) -> None:
        asked = _issued(_call("1", "tool_a", '{"x": 1}'))
        requests = [[asked], [asked, {"role": "tool", "content": "done"}], [asked, {"role": "tool", "content": "done"}]]

        assert turns.tool_call_arguments(requests, "tool_a") == [{"x": 1}]

    def test_leave_out_a_call_whose_arguments_are_not_an_object_and_read_empty_ones_as_none(self) -> None:
        requests = [[_issued(_call("1", "tool_a", '{"x": '), _call("2", "tool_a", "7"), _call("3", "tool_a", ""))]]

        assert turns.tool_call_arguments(requests, "tool_a") == [{}]
