"""Every place that mints a pairing token is listed here, so a new mint site is a reviewed decision.

A pairing token is a bearer credential: whoever holds it acts as the owner on the paths its purpose allows. A new call
site therefore decides who can obtain such a credential. List the file below with its number of calls and what the calls
mint for whom, and make the owner the only audience of the call.

The scan counts the ``create_pairing_token(`` spelling only; a call through an alias is not covered.
"""

from __future__ import annotations

import ast
from pathlib import Path

_APP_ROOT = Path(__file__).resolve().parent.parent.parent / "app"
_MINT = "create_pairing_token"

# file -> (number of calls, what they mint and for whom)
_MINT_SITES: dict[str, tuple[int, str]] = {
    "api/remote_access/router.py": (
        4,
        "the issue endpoint (the owner gets any token, a hub list token the control token of an existing chat, a "
        "control token only the takeover link of its own chat), /mobile/spawn for the chat it has just created, and "
        "the voice ticket endpoint (the holder of a control token gets a one-minute socket ticket for that token's own chat)",
    ),
    "remote_access/pairing.py": (1, "refresh re-issues the same purpose and chat to the holder of a still-valid token"),
    "services/agent/streaming_support/takeover_live_assist.py": (
        1,
        "the takeover link of the run's own chat, written into the browser takeover event of the agent stream",
    ),
}


def mint_call_lines(source: str) -> list[int]:
    """Line numbers of ``create_pairing_token(...)`` calls, as a bare name or as an attribute."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Name) and node.func.id == _MINT)
            or (isinstance(node.func, ast.Attribute) and node.func.attr == _MINT)
        )
    ]


def _calls_per_file() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in _APP_ROOT.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        # Parsing every file in app/ takes seconds; only a file that names the function can call it.
        if _MINT in source and (lines := mint_call_lines(source)):
            found[path.relative_to(_APP_ROOT).as_posix()] = len(lines)
    return found


def test_the_detector_finds_a_mint_call_however_it_is_imported() -> None:
    assert mint_call_lines("create_pairing_token(chat_id=c, purpose=p)") == [1]
    assert mint_call_lines("pairing.create_pairing_token(chat_id=c, purpose=p)") == [1]
    assert mint_call_lines("a = create_pairing_token(c)\nb = create_pairing_token(c)") == [1, 2]


def test_the_detector_ignores_everything_that_is_not_a_mint_call() -> None:
    assert mint_call_lines("def create_pairing_token(): ...") == []
    assert mint_call_lines("note = 'create_pairing_token(x)'") == []
    assert mint_call_lines("handler = create_pairing_token") == []
    assert mint_call_lines("parse_pairing_token(t)") == []


def test_the_mint_sites_are_exactly_the_listed_ones() -> None:
    listed = {rel: count for rel, (count, reason) in _MINT_SITES.items() if count > 0 and reason.strip()}
    found = _calls_per_file()

    assert found == listed, (
        f"(found, listed) mint calls differ: {sorted(found.items() ^ listed.items())}. A pairing token is a bearer "
        "credential: list the new call site in _MINT_SITES with what it mints and for whom, and keep the owner the "
        "only audience."
    )
