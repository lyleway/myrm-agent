"""Unit tests for the composer helpers: the references a captured request carries, the popover picks, the stored messages and the seeded prior chat."""

from __future__ import annotations

import re
from typing import cast

import pytest
from chrome_mcp.client import ChromeMcpClient, McpPage

from tests.support.chrome_mcp_e2e import composer

# The seed route only accepts a marker of this shape.
_SERVER_MARKER_PATTERN = re.compile(r"^[A-Za-z0-9]{1,40}$")

# Stand-ins for the browser handles: the tests replace the one call that would use them.
_CLIENT = cast(ChromeMcpClient, object())
_PAGE = cast(McpPage, object())


def _captured(*refs: object) -> dict[str, object]:
    return {"ready": True, "refs": list(refs)}


def test_sent_prior_chat_ids_reads_the_path_of_every_prior_chat_reference() -> None:
    captured = _captured(
        {"type": "prior_chat", "path": "e2eprior1"},
        {"type": "wiki_concept", "concept_name": "Alpha"},
        {"type": "prior_chat", "path": "e2eprior2"},
    )

    assert composer.sent_prior_chat_ids(captured) == ["e2eprior1", "e2eprior2"]


def test_sent_wiki_concepts_keep_the_order_sent_and_skip_other_references() -> None:
    captured = _captured(
        {"type": "wiki_concept", "concept_name": "Beta"},
        {"type": "prior_chat", "path": "e2eprior1"},
        {"type": "wiki_concept", "concept_name": "Alpha"},
    )

    assert composer.sent_wiki_concepts(captured) == ["Beta", "Alpha"]


@pytest.mark.parametrize(
    "captured",
    [{}, {"refs": None}, {"refs": "not-a-list"}, {"refs": [None, 3, "text"]}],
    ids=["no-refs-key", "null-refs", "refs-not-a-list", "entries-not-objects"],
)
def test_sent_references_are_empty_when_the_capture_holds_no_usable_references(captured: dict[str, object]) -> None:
    assert composer.sent_prior_chat_ids(captured) == []
    assert composer.sent_wiki_concepts(captured) == []


def test_seed_tags_the_prior_chat_with_its_own_marker_and_warms_the_composer_route(monkeypatch: pytest.MonkeyPatch) -> None:
    posted: list[tuple[str, str]] = []
    warmed: list[str] = []

    def http_json(method: str, url: str) -> dict[str, str]:
        posted.append((method, url))
        return {"prior_chat_id": "e2eprior0a1b2c3d", "composer_chat_id": "e2ecomp4e5f6a7b", "ui_path": "/e2ecomp4e5f6a7b"}

    monkeypatch.setattr(composer, "http_json", http_json)
    monkeypatch.setattr(composer, "warm_ui_route", warmed.append)

    seed = composer.seed_prior_chat_for_composer("http://127.0.0.1:18081")

    assert _SERVER_MARKER_PATTERN.fullmatch(seed.marker)
    assert posted == [("POST", f"http://127.0.0.1:18081/api/v1/chats/test/seed-prior-chat-fixture?marker={seed.marker}")]
    assert (seed.prior_chat_id, seed.composer_path) == ("e2eprior0a1b2c3d", "/e2ecomp4e5f6a7b")
    assert warmed == ["/e2ecomp4e5f6a7b"]


def test_seed_asks_for_an_incognito_composer_chat_only_on_request(monkeypatch: pytest.MonkeyPatch) -> None:
    posted: list[str] = []

    def http_json(method: str, url: str) -> dict[str, str]:
        posted.append(url)
        return {"prior_chat_id": "e2eprior1", "composer_chat_id": "e2ecomp1", "ui_path": "/e2ecomp1"}

    monkeypatch.setattr(composer, "http_json", http_json)
    monkeypatch.setattr(composer, "warm_ui_route", lambda path: None)

    plain = composer.seed_prior_chat_for_composer("http://127.0.0.1:18081")
    private = composer.seed_prior_chat_for_composer("http://127.0.0.1:18081", incognito=True)

    assert "incognito_composer" not in posted[0]
    assert posted[1].endswith(f"?marker={private.marker}&incognito_composer=true")
    assert plain.marker != private.marker


@pytest.mark.parametrize(
    ("captured", "incognito"),
    [({"incognito": True}, True), ({"incognito": False}, False), ({}, False), ({"incognito": "true"}, False)],
    ids=["incognito", "ordinary", "no-key", "not-a-boolean"],
)
def test_sent_incognito_is_true_only_when_the_request_said_so(captured: dict[str, object], incognito: bool) -> None:
    assert composer.sent_incognito(captured) is incognito


def _live_reply(monkeypatch: pytest.MonkeyPatch, state: dict[str, object]) -> dict[str, object]:
    monkeypatch.setattr(composer, "wait_for_state", lambda client, page, expression, *, timeout_sec: state)
    return composer.wait_for_live_reply(_CLIENT, _PAGE, timeout_sec=1.0)


def test_a_finished_turn_returns_its_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    state: dict[str, object] = {"ready": True, "reply": "e2eabc", "toolNames": [], "pendingTools": []}

    assert _live_reply(monkeypatch, state) == state


def test_a_turn_waiting_for_a_tool_approval_fails_at_once_naming_the_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    state: dict[str, object] = {"ready": True, "reply": "", "toolNames": [], "pendingTools": ["grep_tool"]}

    with pytest.raises(AssertionError, match="grep_tool"):
        _live_reply(monkeypatch, state)


def test_a_turn_that_never_answers_is_reported_as_having_no_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    state: dict[str, object] = {"ready": False, "reply": "", "toolNames": [], "pendingTools": []}

    with pytest.raises(AssertionError, match="no reply"):
        _live_reply(monkeypatch, state)


def test_each_seed_gets_a_marker_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        composer,
        "http_json",
        lambda method, url: {"prior_chat_id": "e2eprior1", "composer_chat_id": "e2ecomp1", "ui_path": "/e2ecomp1"},
    )
    monkeypatch.setattr(composer, "warm_ui_route", lambda path: None)

    markers = {composer.seed_prior_chat_for_composer("http://127.0.0.1:18081").marker for _ in range(5)}

    assert len(markers) == 5


@pytest.mark.parametrize(
    "seeded",
    [
        {"prior_chat_id": "", "composer_chat_id": "e2ecomp1"},
        {"prior_chat_id": "e2eprior1", "composer_chat_id": ""},
        {"prior_chat_id": "other1", "composer_chat_id": "e2ecomp1"},
    ],
    ids=["no-prior-chat", "no-composer-chat", "prior-chat-id-not-a-fixture"],
)
def test_seed_refuses_a_response_that_does_not_name_both_fixture_chats(
    monkeypatch: pytest.MonkeyPatch, seeded: dict[str, str]
) -> None:
    monkeypatch.setattr(composer, "http_json", lambda method, url: seeded)
    monkeypatch.setattr(composer, "warm_ui_route", lambda path: None)

    with pytest.raises(AssertionError):
        composer.seed_prior_chat_for_composer("http://127.0.0.1:18081")


def test_sent_file_references_read_the_path_and_lines_of_workspace_files_only() -> None:
    captured = _captured(
        {"type": "workspace_file", "path": "notes.txt"},
        {"type": "wiki_concept", "concept_name": "Alpha"},
        {"type": "workspace_file", "path": "src/app.py", "start_line": 3, "end_line": 4},
    )

    assert composer.sent_file_references(captured) == [("notes.txt", None, None), ("src/app.py", 3, 4)]


def test_sent_file_references_take_a_line_only_when_it_is_a_number() -> None:
    captured = _captured({"type": "workspace_file", "path": "a.txt", "start_line": "3", "end_line": True})

    assert composer.sent_file_references(captured) == [("a.txt", None, None)]
    assert composer.sent_file_references({}) == []


def test_sent_reference_count_counts_references_of_every_type() -> None:
    assert composer.sent_reference_count(_captured({"type": "prior_chat"}, {"type": "workspace_file"})) == 2
    assert composer.sent_reference_count(_captured()) == 0
    assert composer.sent_reference_count({"refs": "not-a-list"}) == 0
    assert composer.sent_reference_count({}) == 0


def test_stored_user_messages_are_the_user_turns_oldest_first(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: list[tuple[str, str]] = []
    messages = [
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "second"},
    ]

    def http_json(method: str, url: str) -> dict[str, object]:
        requested.append((method, url))
        return {"data": {"messages": messages}}

    monkeypatch.setattr(composer, "http_json", http_json)

    assert composer.stored_user_messages("http://127.0.0.1:18081", "chat1") == ["first", "second"]
    assert requested == [("GET", "http://127.0.0.1:18081/api/v1/chats/chat1/messages")]


@pytest.mark.parametrize(
    "body",
    [{}, {"data": None}, {"data": {"messages": "none"}}, ["not", "a", "body"]],
    ids=["empty", "no-data", "messages-not-a-list", "body-not-an-object"],
)
def test_stored_user_messages_refuse_a_body_without_a_message_list(monkeypatch: pytest.MonkeyPatch, body: object) -> None:
    monkeypatch.setattr(composer, "http_json", lambda method, url: body)

    with pytest.raises(AssertionError):
        composer.stored_user_messages("http://127.0.0.1:18081", "chat1")


class _Clock:
    """A stand-in for the ``time`` module that moves only when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _stored_chat(monkeypatch: pytest.MonkeyPatch, *snapshots: list[dict[str, str]]) -> _Clock:
    """Make the stored chat read back one snapshot per request, the last one from then on."""
    clock = _Clock()
    served = iter(snapshots)
    latest: list[dict[str, str]] = []

    def http_json(method: str, url: str) -> dict[str, object]:
        nonlocal latest
        latest = next(served, latest)
        return {"data": {"messages": latest}}

    monkeypatch.setattr(composer, "http_json", http_json)
    monkeypatch.setattr(composer, "time", clock)
    return clock


def test_the_stored_reply_is_the_answer_that_follows_the_last_copy_of_the_asked_message(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _stored_chat(
        monkeypatch,
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "first answer"},
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "second answer"},
        ],
    )

    assert composer.wait_for_stored_reply("http://127.0.0.1:18081", "chat1", after="hello", timeout_sec=30.0) == "second answer"
    assert clock.sleeps == []


def test_a_reply_the_server_has_not_stored_yet_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = {"role": "user", "content": "hello"}
    clock = _stored_chat(
        monkeypatch,
        [{"role": "user", "content": "earlier"}],
        [asked],
        [asked, {"role": "assistant", "content": ""}],
        [asked, {"role": "assistant", "content": "hi"}],
    )

    assert composer.wait_for_stored_reply("http://127.0.0.1:18081", "chat1", after="hello", timeout_sec=30.0) == "hi"
    assert len(clock.sleeps) == 3


def test_a_reply_that_never_gets_stored_is_reported_with_what_the_server_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = _stored_chat(monkeypatch, [{"role": "user", "content": "hello"}])

    with pytest.raises(AssertionError, match=r"no reply to 'hello' within 5\.0s.*\('user', 'hello'\)"):
        composer.wait_for_stored_reply("http://127.0.0.1:18081", "chat1", after="hello", timeout_sec=5.0)
    assert sum(clock.sleeps) >= 5.0


def _fake_popover_page(monkeypatch: pytest.MonkeyPatch, composer_text: str) -> list[str]:
    """Replace every page call of a popover pick; the returned list records them in order."""
    calls: list[str] = []
    monkeypatch.setattr(composer, "type_composer_text", lambda client, page, text: calls.append(f"type:{text}"))

    def wait_for_state(client: ChromeMcpClient, page: McpPage, expression: str, *, timeout_sec: float) -> dict[str, object]:
        calls.append(f"wait:{expression}")
        return {"ready": True}

    def evaluate(client: ChromeMcpClient, page: McpPage, expression: str, *, timeout_sec: float) -> dict[str, object]:
        calls.append(f"evaluate:{expression}")
        return {"ready": True, "ok": True, "value": composer_text}

    monkeypatch.setattr(composer, "wait_for_state", wait_for_state)
    monkeypatch.setattr(composer, "_evaluate", evaluate)
    return calls


def test_pick_mention_types_the_query_picks_the_entry_and_waits_for_its_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_popover_page(monkeypatch, "  @notes.txt  ")

    token = composer.pick_mention(_CLIENT, _PAGE, "@notes", "notes.txt", "workspace_file")

    assert token == "@notes.txt"
    assert calls[0] == "type:@notes"
    assert calls[1].startswith("wait:") and '"notes.txt"' in calls[1] and "if (false && match)" in calls[1]
    assert calls[2].startswith("evaluate:") and '"notes.txt"' in calls[2] and "if (true && match)" in calls[2]
    assert calls[3].startswith("wait:") and "mentionReferences" in calls[3] and '"workspace_file"' in calls[3]


def test_select_prior_chat_mention_picks_the_history_hit_of_its_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_popover_page(monkeypatch, "@chat:e2eabc")

    assert composer.select_prior_chat_mention(_CLIENT, _PAGE, "e2eabc") == "@chat:e2eabc"
    assert calls[0] == "type:@chat:e2eabc"
    assert '"e2eabc"' in calls[1] and '"prior_chat"' in calls[3]


@pytest.mark.parametrize(("typed", "expected"), [(None, "/context"), ("ctx", "/ctx")], ids=["own-name", "alias"])
def test_pick_slash_command_types_the_alias_but_picks_the_command(
    monkeypatch: pytest.MonkeyPatch, typed: str | None, expected: str
) -> None:
    calls = _fake_popover_page(monkeypatch, "")

    composer.pick_slash_command(_CLIENT, _PAGE, "context", typed=typed)

    assert calls[0] == f"type:{expected}"
    assert '"/context"' in calls[1] and '"/context"' in calls[2]


@pytest.mark.parametrize("request_count", [1, 2])
def test_wait_for_stream_request_waits_for_the_requested_number_of_requests(
    monkeypatch: pytest.MonkeyPatch, request_count: int
) -> None:
    waited: list[str] = []

    def wait_for_state(client: ChromeMcpClient, page: McpPage, expression: str, *, timeout_sec: float) -> dict[str, object]:
        waited.append(expression)
        return {"ready": True, "refs": []}

    monkeypatch.setattr(composer, "wait_for_state", wait_for_state)

    composer.wait_for_stream_request(_CLIENT, _PAGE, request_count=request_count)

    assert f"capture.length >= {request_count}" in waited[0]


def test_a_stream_request_that_never_comes_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(composer, "wait_for_state", lambda client, page, expression, *, timeout_sec: {"ready": False})

    with pytest.raises(AssertionError):
        composer.wait_for_stream_request(_CLIENT, _PAGE, request_count=2)
