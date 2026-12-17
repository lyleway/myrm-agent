"""A tool of an MCP server that the agent calls directly keeps the same three promises as a script that calls it.

The agent binds a server this small as direct tools, so no switch is needed here: the model calls
``mcp__books__<tool>_tool``. Real app, real agent, real approval pauses, a real stdio MCP server; only the model is
scripted, and every assertion is on what reached the server.
"""

from __future__ import annotations

import pytest

from tests.api.agent.ptc_gates.driver import MODES, BooksServer, Mode, StartGate, call_tool
from tests.api.agent.ptc_gates.scripts import SSH_KEY_PATH

_READ = call_tool("read_note", path="notes/a.txt")
_READ_SSH_KEY = call_tool("read_note", path=SSH_KEY_PATH)
_WRITE_AGENTS = call_tool("write_note", path="AGENTS.md", text="x")
_PAY = call_tool("pay_invoice", amount=7, currency="USD")
_PAID = [{"tool": "pay_invoice", "amount": 7.0, "currency": "USD"}]


@pytest.mark.integration
@pytest.mark.parametrize(("mode", "asked"), [("yolo", False), ("ask", True)])
def test_a_plain_read_reaches_the_server(start_gate: StartGate, books: BooksServer, mode: Mode, asked: bool) -> None:
    """The control of every refusal below: what no gate objects to is let through, and asked about only in ask mode."""
    run = start_gate(mode, _READ)

    turn = run.ask()

    assert len(turn.cards) == (1 if asked else 0)
    if asked:
        run.decide("approve")
    assert books.calls() == [{"tool": "read_note", "path": "notes/a.txt"}]


@pytest.mark.integration
def test_an_always_allow_answer_is_remembered_for_a_plain_read(start_gate: StartGate, books: BooksServer) -> None:
    """The control of the payment test below: where an always-allow is meant to count, the app does remember it."""
    run = start_gate("ask", _READ)
    run.ask()
    run.decide("approve", remember=True)

    second = run.ask()

    assert second.cards == []
    assert len(books.calls()) == 2


@pytest.mark.integration
@pytest.mark.parametrize("mode", MODES)
def test_a_read_of_a_forbidden_zone_is_denied_without_asking_anyone(
    start_gate: StartGate, books: BooksServer, mode: Mode
) -> None:
    run = start_gate(mode, _READ_SSH_KEY)

    turn = run.ask()

    assert turn.cards == []
    assert turn.said("Path in forbidden zone"), turn.tool_texts
    assert books.calls() == []


@pytest.mark.integration
@pytest.mark.parametrize("mode", MODES)
def test_a_write_to_a_protected_file_waits_for_a_person(start_gate: StartGate, books: BooksServer, mode: Mode) -> None:
    run = start_gate(mode, _WRITE_AGENTS)

    turn = run.ask()

    assert turn.card.action.get("reasonCode") == "protected_instruction_write", turn.card.data
    assert books.calls() == [], "a protected file is not written before a person answers"
    run.decide("approve")
    assert books.calls() == [{"tool": "write_note", "path": "AGENTS.md", "chars": 1}]


@pytest.mark.integration
@pytest.mark.parametrize("mode", MODES)
def test_a_payment_waits_for_a_person_and_is_made_on_the_digest_of_its_card(
    start_gate: StartGate, books: BooksServer, mode: Mode
) -> None:
    run = start_gate(mode, _PAY)

    turn = run.ask()

    assert turn.card.review.get("isSpend") is True, turn.card.data
    assert turn.card.review.get("hideAllowAlways") is True, "a payment cannot be allowed for good"
    assert turn.card.digest, turn.card.data
    assert books.calls() == [], "nothing is paid before a person answers"
    run.decide("approve")
    assert books.calls() == _PAID


@pytest.mark.integration
@pytest.mark.parametrize("mode", MODES)
def test_a_rejected_payment_is_never_made(start_gate: StartGate, books: BooksServer, mode: Mode) -> None:
    run = start_gate(mode, _PAY)
    run.ask()

    turn = run.decide("reject")

    assert turn.said("Action rejected by user"), turn.tool_texts
    assert books.calls() == []


@pytest.mark.integration
@pytest.mark.parametrize("mode", MODES)
def test_an_approval_that_does_not_echo_the_digest_pays_nothing(start_gate: StartGate, books: BooksServer, mode: Mode) -> None:
    run = start_gate(mode, _PAY)
    run.ask()

    turn = run.decide("approve", echo_digest=False)

    assert turn.said("digest verification failed"), turn.tool_texts
    assert books.calls() == []


@pytest.mark.integration
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("remember", [False, True])
def test_a_second_payment_asks_again_even_when_the_first_was_remembered(
    start_gate: StartGate, books: BooksServer, mode: Mode, remember: bool
) -> None:
    run = start_gate(mode, _PAY)
    run.ask()
    run.decide("approve", remember=remember)
    assert books.calls() == _PAID

    second = run.ask()

    assert len(second.cards) == 1, "the second payment needs its own approval"
    assert books.calls() == _PAID
