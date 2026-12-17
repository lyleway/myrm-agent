"""Grammar of key text: how a string splits into parts, before any part is looked up.

[INPUT]
- keys.model::KeyRejection, RejectionKind (POS: the refusal the grammar returns)
- keys.vocabulary::OPERATOR_TOKENS, resolve_key_name (POS: the printable operators that are never key names, and a keysym name resolved to its key)

[OUTPUT]
- MAX_PARTS: the longest combination, four modifiers and one main key
- split_key_text: key text -> its '+'-separated parts, or the refusal that says what is wrong with the text
- lone_operator, operator_rejection: the refusal for a lone printable operator (platform-free, so the approval
  preflight shares it with the interpreter)
- shown: a bounded quotation of the model's own text for a refusal

[POS]
Platform-free first stage of key interpretation. Only '+' separates parts (`cmd-q` is one unknown part), a trailing
`++` or `+ +` is the plus key itself, and text that is not plain ASCII, carries control characters or is longer than a
key name can be never reaches the vocabulary.
"""

from __future__ import annotations

import re

from myrm_agent_harness.toolkits.computer_use.keys.model import KeyRejection, RejectionKind
from myrm_agent_harness.toolkits.computer_use.keys.vocabulary import OPERATOR_TOKENS, resolve_key_name

MAX_KEY_TEXT_LENGTH = 256
MAX_PARTS = 5

_ASCII_WHITESPACE = " \t\r\n"
# Control characters other than the whitespace trimmed at both ends, and everything outside ASCII: a key name is plain
# ASCII, and an invisible or look-alike character must not carry a part past the vocabulary.
_FORBIDDEN_CHARACTER = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|[^\x00-\x7f]")
_ONE_KEY_HINT = "Send one key such as Return, or one combination such as ctrl+c."
_SHOWN_LIMIT = 40


def shown(text: str) -> str:
    """The model's own text, quoted and bounded, for a refusal that names it."""
    return repr(text if len(text) <= _SHOWN_LIMIT else f"{text[:_SHOWN_LIMIT]}...")


def split_key_text(text: str) -> tuple[str, ...] | KeyRejection:
    if len(text) > MAX_KEY_TEXT_LENGTH:
        return KeyRejection.invalid(f"Key text is longer than {MAX_KEY_TEXT_LENGTH} characters.", _ONE_KEY_HINT)
    if _FORBIDDEN_CHARACTER.search(text):
        return KeyRejection.invalid(
            "Key text contains a control or non-ASCII character.",
            "Use plain ASCII key names joined with '+', for example ctrl+shift+t.",
        )
    trimmed = text.strip(_ASCII_WHITESPACE)
    if not trimmed:
        return KeyRejection.invalid("Key text is empty.", _ONE_KEY_HINT)
    if trimmed == "+":
        return ("+",)
    raw = [part.strip(_ASCII_WHITESPACE) for part in trimmed.split("+")]
    # A trailing "++" or "+ +" is the plus key after the '+' that joins it to its modifiers.
    parts = [*raw[:-2], "+"] if len(raw) >= 3 and raw[-1] == "" and raw[-2] == "" else raw
    if "" in parts:
        return KeyRejection.invalid(
            f"Key text {shown(text)} has an empty part beside a '+'.",
            "Join key names with single '+' signs and none at either end, for example ctrl+shift+t.",
        )
    if len(parts) > MAX_PARTS:
        return KeyRejection.invalid(
            "Key combination has more than 4 modifiers plus one key.",
            "Use at most four modifiers (ctrl, alt, shift, meta) and one key.",
        )
    return tuple(parts)


def lone_operator(parts: tuple[str, ...]) -> KeyRejection | None:
    """The refusal when the whole key text is one printable operator, as the character or as its keysym name
    (`slash`); a modifier combination (`ctrl+/`) is not.
    """
    if len(parts) != 1 or (parts[0] not in OPERATOR_TOKENS and resolve_key_name(parts[0]) not in OPERATOR_TOKENS):
        return None
    return KeyRejection(
        RejectionKind.OPERATOR,
        f"Rejected printable operator {parts[0]!r} as a key name. "
        "Use desktop_vision_tool action=type (or desktop_interact_tool type/set_value), "
        "or click the matching calculator/@dref button via desktop_interact_tool.",
        "Printable operators are not keyboard key names. Use action=type to enter the character, "
        "or desktop_interact_tool to click the calculator/@dref button.",
    )


def operator_rejection(text: str) -> KeyRejection | None:
    parts = split_key_text(text)
    return None if isinstance(parts, KeyRejection) else lone_operator(parts)
