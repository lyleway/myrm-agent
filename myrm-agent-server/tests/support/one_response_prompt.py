"""The words that make a live model put every call a test lists into its first response.

[INPUT]
- (standard library only)

[OUTPUT]
- one_response_rules(): the system prompt of an agent that is handed a list of calls
- one_response_request(): the message that lists the calls and asks for all of them in one response

[POS]
Shared by tests/support/tool_order_probe.py (the batch a Stop is pressed on), tests/support/delegation_chores.py,
tests/e2e/test_parallel_delegation_queue_live_chrome_e2e.py (the delegations) and
tests/e2e/test_parallel_tool_order_live_chrome_e2e.py (the four shell commands). A model that is not told it gets every result together
afterwards makes the first call, waits for its result and lists the next ones in a later response, so no call is ever waiting behind
another; saying so, and that no call needs another's result, keeps the whole list in one response.
"""

from __future__ import annotations

from collections.abc import Sequence

_NUMBER_WORDS = {3: "three", 4: "four", 8: "eight", 12: "twelve"}


def one_response_rules(role: str, *, how_they_run: str, noun: str) -> str:
    """The system prompt: ``role``, how the calls of one response run, and what to do with a list of ``noun`` (plural)."""
    return (
        f"{role} {how_they_run}, and you get every result together afterwards. A user who lists several {noun} wants every one of them "
        "in your very next response, before any result exists: you never need one result before you make the next call. "
        f"Never combine {noun} into one call."
    )


def one_response_request(calls: Sequence[str], *, note: str = "") -> str:
    """The message that numbers ``calls`` and asks for all of them in one response; ``note`` is one sentence about them."""
    word = _NUMBER_WORDS[len(calls)]
    ask = f"Make these {word} calls in your next response, all {word} in that one response; you get all {word} results together afterwards."
    lines = "\n".join(f"{number}. {call}" for number, call in enumerate(calls, start=1))
    return f"{' '.join(part for part in (ask, note, 'None of the calls needs the result of another:') if part)}\n{lines}"
