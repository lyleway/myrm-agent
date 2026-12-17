"""Give an E2E page the user activation a real click would give it.

Chrome keeps every ``AudioContext`` suspended until the page has had a user gesture, and it opens no window for a script
that has not had one, and the browser orchestrator evaluates scripts without one. One ``Runtime.evaluate`` flagged as a user
gesture, sent over a DevTools session of its own, is what a page needs to record or play sound or to open a popup: its
activation lasts until the page navigates, and every context created after it starts running.
"""

from __future__ import annotations

from chrome_mcp.client import McpPage

from .devtools_session import page_devtools_session


def evaluate_with_user_gesture(page: McpPage, expression: str) -> object:
    """Run ``expression`` in ``page`` as a click would run it, with the user gesture, and return its value."""
    with page_devtools_session(page) as session:
        outcome = session.call("Runtime.evaluate", {"expression": expression, "userGesture": True, "returnByValue": True}).get(
            "result"
        )
    assert isinstance(outcome, dict), f"the page answered no result: {outcome}"
    return outcome.get("value")


def grant_user_activation(page: McpPage) -> None:
    """Mark ``page`` as having had a user gesture; grant it again after every navigation or reload."""
    # The expression only reads the flag back: the gesture is what the evaluate carries, and the flag proves the page took it.
    taken = evaluate_with_user_gesture(page, "navigator.userActivation.hasBeenActive")
    assert taken is True, f"the page did not take the user activation: {taken}"
