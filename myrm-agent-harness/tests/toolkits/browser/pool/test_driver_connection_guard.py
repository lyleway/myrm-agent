"""``keep_message_loop_alive`` makes the client of the driver drop a creation under a parent it no longer has.

patchright's ``Connection.dispatch`` raises ``KeyError`` for such a creation, and that ends the client's whole message
loop. The driver sends one when a call that was still unanswered at the close of its page is answered afterwards
(``test_pool_close_after_stalled_start_real_browser`` runs it against a real Chromium).
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from types import SimpleNamespace
from typing import cast

import pytest
from patchright._impl._connection import Connection
from patchright._impl._helper import ParsedMessagePayload

from myrm_agent_harness.toolkits.browser.pool.driver_connection_guard import keep_message_loop_alive

_PAGE = "page@1"


def _client(*guids: str) -> Connection:
    """The parts of a ``Connection`` that ``dispatch`` reads: the objects the client holds, and not being closed."""
    return cast(Connection, SimpleNamespace(_closed_error=None, _objects=dict.fromkeys(guids)))


def _creation_under(parent: str) -> ParsedMessagePayload:
    return {
        "guid": parent,
        "method": "__create__",
        "params": {"type": "Disposable", "guid": "disposable@2", "initializer": {}},
    }


@pytest.fixture
def received(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[ParsedMessagePayload]]:
    """The messages the dispatch under the guard hands on; the class is put back as it was after the test."""
    handed_on: list[ParsedMessagePayload] = []
    monkeypatch.setattr(Connection, "dispatch", lambda _connection, message: handed_on.append(message))
    keep_message_loop_alive()
    yield handed_on


def test_the_library_raises_for_a_creation_under_a_gone_parent() -> None:
    """Fails when patchright skips such a creation itself, and ``driver_connection_guard`` with its call sites can go,
    or when it keeps its objects elsewhere than ``_objects``, and the guard has to follow."""
    library_dispatch = inspect.unwrap(Connection.dispatch)

    with pytest.raises(KeyError, match=_PAGE):
        library_dispatch(_client(), _creation_under(_PAGE))


def test_a_creation_under_a_parent_the_client_no_longer_has_is_dropped(received: list[ParsedMessagePayload]) -> None:
    Connection.dispatch(_client(), _creation_under(_PAGE))

    assert received == []


def test_a_creation_under_a_parent_the_client_has_goes_on_to_the_library(received: list[ParsedMessagePayload]) -> None:
    creation = _creation_under(_PAGE)

    Connection.dispatch(_client(_PAGE), creation)

    assert received == [creation]


def test_every_other_message_goes_on_to_the_library_even_for_an_object_the_client_does_not_have(
    received: list[ParsedMessagePayload],
) -> None:
    """The library decides on these (an answer, an event); only the creation is known to be harmless to drop."""
    answer: ParsedMessagePayload = {"id": "3", "result": {}}
    event: ParsedMessagePayload = {"guid": _PAGE, "method": "close"}

    Connection.dispatch(_client(), answer)
    Connection.dispatch(_client(), event)

    assert received == [answer, event]


def test_a_connection_that_keeps_its_objects_under_another_name_is_left_to_the_library(
    received: list[ParsedMessagePayload],
) -> None:
    """A release that renames the private registry must not make the guard fail every creation."""
    creation = _creation_under(_PAGE)

    Connection.dispatch(cast(Connection, SimpleNamespace(_closed_error=None)), creation)

    assert received == [creation]


def test_installing_twice_guards_once(received: list[ParsedMessagePayload]) -> None:
    guarded = Connection.dispatch
    keep_message_loop_alive()
    creation = _creation_under(_PAGE)

    Connection.dispatch(_client(_PAGE), creation)

    assert Connection.dispatch is guarded
    assert received == [creation]
