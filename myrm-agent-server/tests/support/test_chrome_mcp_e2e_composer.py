"""Unit tests for the composer helpers: the references a captured request carries and the seeded prior chat."""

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
