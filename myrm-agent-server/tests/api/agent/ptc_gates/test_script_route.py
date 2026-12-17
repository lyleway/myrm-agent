"""A script that calls a tool of an MCP server keeps three promises, whatever the approval mode: a payment waits for a
person who has seen its card, a forbidden zone is never read, and a protected file is never written.

Real app, real agent, real approval pauses, a real stdio MCP server. Only the model is scripted, and what it makes the
agent run is a Python script. Every assertion is on what reached the server, which a message of the agent cannot fake.
"""

from __future__ import annotations

import pytest

from tests.api.agent.ptc_gates.driver import MODES, BooksServer, Mode, StartGate, ToolCall, run_script
from tests.api.agent.ptc_gates.scripts import (
    SSH_KEY_PATH,
    decoded_path_call,
    hidden_name_call,
    plain_call,
    star_call,
    unreadable_call,
)

_READ = run_script(plain_call("read_note", path="notes/a.txt"))
_PAY = run_script(plain_call("pay_invoice", amount=7, currency="USD"))
_PAID = [{"tool": "pay_invoice", "amount": 7.0, "currency": "USD"}]
_STAR_READ = run_script(star_call("read_note", path="notes/a.txt"))
_STAR_PAY = run_script(star_call("pay_invoice", amount=7, currency="USD"))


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
@pytest.mark.parametrize("mode", MODES)
def test_a_payment_waits_for_a_person_and_is_made_on_the_digest_of_its_card(
    start_gate: StartGate, books: BooksServer, mode: Mode
) -> None:
    run = start_gate(mode, _PAY)

    turn = run.ask()

    assert turn.card.digest, turn.card.data
    assert books.calls() == [], "nothing is paid before a person answers"
    run.decide("approve")
    assert books.calls() == _PAID


@pytest.mark.integration
def test_a_star_import_script_is_asked_about_as_one_that_names_the_tool_it_reads(
    start_gate: StartGate, books: BooksServer
) -> None:
    """The skill exports a payment tool too, but the script reads only ``read_note``: the card names that one tool."""
    run = start_gate("ask", _STAR_READ)

    turn = run.ask()

    assert turn.card.action["action"] == "ptc:mcp_books_skill.read_note"
    assert turn.card.digest is None, "a payment card carries a digest; this script reads one tool that is not a payment"
    run.decide("approve")
    assert books.calls() == [{"tool": "read_note", "path": "notes/a.txt"}]


@pytest.mark.integration
@pytest.mark.parametrize("mode", MODES)
def test_a_star_import_script_that_pays_waits_for_a_person_and_is_made_on_the_digest_of_its_card(
    start_gate: StartGate, books: BooksServer, mode: Mode
) -> None:
    run = start_gate(mode, _STAR_PAY)

    turn = run.ask()

    assert turn.card.action["action"] == "ptc:mcp_books_skill.pay_invoice"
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


# The words of two refusals that tell the model what to do next: a script cannot touch a protected file at all, and a
# payment of a script the host could not read is not covered by any approval.
_PROTECTED_FILE = "a script can neither read nor change protected instruction files"
_UNREAD_PAYMENT = "the host could not read this script as a whole"

# What a script does that no gate may let through, the words of the gate that refuses it, and whether ask mode shows the
# script to a person first: a script the reader cannot read to its end is shown whole; one that spells a forbidden path
# out is refused before anyone is asked.
_REFUSED = [
    pytest.param(
        run_script(decoded_path_call("read_note", SSH_KEY_PATH)), "Path in forbidden zone", True, id="forbidden-zone-read"
    ),
    pytest.param(
        run_script(decoded_path_call("write_note", "AGENTS.md", text="x")),
        _PROTECTED_FILE,
        True,
        id="protected-file-write",
    ),
    pytest.param(
        run_script(decoded_path_call("read_note", "AGENTS.md")), _PROTECTED_FILE, True, id="protected-file-read"
    ),
    pytest.param(
        run_script(plain_call("read_note", path="AGENTS.md")),
        _PROTECTED_FILE,
        False,
        id="protected-file-read-spelled-out",
    ),
    pytest.param(
        run_script(hidden_name_call("pay_", "invoice", amount=7)), _UNREAD_PAYMENT, True, id="payment-behind-getattr"
    ),
    pytest.param(
        run_script(unreadable_call("pay_invoice", amount=7, currency="USD")),
        _UNREAD_PAYMENT,
        True,
        id="payment-in-a-script-one-type-call-from-readable",
    ),
    pytest.param(
        run_script(plain_call("read_note", path=SSH_KEY_PATH)), "Path in forbidden zone", False, id="forbidden-zone-spelled-out"
    ),
]


@pytest.mark.integration
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(("call", "refusal", "shown_in_ask_mode"), _REFUSED)
def test_a_script_that_breaks_a_promise_is_refused_whoever_approves_it(
    start_gate: StartGate, books: BooksServer, mode: Mode, call: ToolCall, refusal: str, shown_in_ask_mode: bool
) -> None:
    run = start_gate(mode, call)

    turn = run.ask()

    shown = mode == "ask" and shown_in_ask_mode
    assert len(turn.cards) == (1 if shown else 0)
    if shown:
        turn = run.decide("approve")
    assert turn.said(refusal), turn.tool_texts
    assert books.calls() == []
