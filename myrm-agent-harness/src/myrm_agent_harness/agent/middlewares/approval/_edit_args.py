"""The arguments an approved edit runs with: what the person changed, laid over what the call asked for.

[INPUT]
- core.security.redact::redact_for_display (POS: the form of a call's arguments the approval card shows, which a client edits and sends back)

[OUTPUT]
- restore_untouched_args: the edited arguments, with every key the person left as the card showed it taken back from the call.

[POS]
The card shows a call's arguments with credentials masked and invisible characters escaped, and neither can be undone.
A client sends the whole shown dictionary back after one change, so every masked credential and every escape would run
in place of the real value. ``_batch_decisions`` and the correction hook restore them before they judge or report an
edit.
"""

from __future__ import annotations

from collections.abc import Mapping

from myrm_agent_harness.core.security.redact import redact_for_display


def _same_value(sent: object, shown: object) -> bool:
    """Whether ``sent`` is ``shown`` exactly, of the same JSON type: ``true`` is not ``1`` and ``1.5`` is not ``"1.5"``."""
    if isinstance(sent, dict) and isinstance(shown, dict):
        return sent.keys() == shown.keys() and all(_same_value(item, shown[name]) for name, item in sent.items())
    if isinstance(sent, list) and isinstance(shown, list):
        return len(sent) == len(shown) and all(map(_same_value, sent, shown))
    return type(sent) is type(shown) and sent == shown


def restore_untouched_args(original_args: Mapping[str, object], edited_args: Mapping[str, object]) -> dict[str, object]:
    """``edited_args`` with each key whose value is what the card showed for it taken back from ``original_args``.

    A key the call did not have, or one whose value differs from what the card showed, is the person's edit and stays as
    sent. A key the edit leaves out stays out: the edit replaces the arguments as a whole. A value the person types to
    equal the card's own text (a masked credential, an escape) is read as untouched.
    """
    shown = redact_for_display(dict(original_args))
    return {
        key: original_args[key] if key in original_args and _same_value(value, shown.get(key)) else value
        for key, value in edited_args.items()
    }
