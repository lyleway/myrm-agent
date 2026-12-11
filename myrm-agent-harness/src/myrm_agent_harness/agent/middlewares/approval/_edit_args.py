"""The arguments an approved edit runs with: what the person changed, laid over what the call asked for.

[INPUT]
- core.security.redact::redact_for_display (POS: the form of a call's arguments the approval card shows, which a client edits and sends back)

[OUTPUT]
- restore_untouched_args: the edited arguments, with every part the person left as the card showed it taken back from the call.

[POS]
The card shows a call's arguments with credentials masked and invisible characters escaped, and neither can be undone.
A client sends the whole shown dictionary back after one change, so every masked credential and every escape would run
in place of the real value. ``_batch_decisions`` and the correction hook restore them before they judge or report an
edit. The restore goes down into dictionaries and equal-length lists, so one changed key inside a nested value costs
only that key, and it compares numbers as the double a browser holds, so an integer above 2**53 that the card's JSON
round trip rounded is still the call's own.
"""

from __future__ import annotations

from collections.abc import Mapping

from myrm_agent_harness.core.security.redact import redact_for_display


def _same_number(sent: int | float, shown: int | float) -> bool:
    """Whether the two are the same double, which is all a browser keeps of a number it parsed and printed again."""
    try:
        return float(sent) == float(shown)
    except OverflowError:
        # An integer beyond the double range has no rounded form for a browser to send back: only itself is untouched.
        return sent == shown


def _same_value(sent: object, shown: object) -> bool:
    """Whether ``sent`` is ``shown``, of the same JSON type: ``true`` is not ``1`` and ``1.5`` is not ``"1.5"``.

    Numbers are one type and meet as doubles, so ``1`` is ``1.0`` and a rounded integer is the integer it came from.
    """
    if isinstance(sent, bool) or isinstance(shown, bool):
        return type(sent) is type(shown) and sent == shown
    if isinstance(sent, int | float) and isinstance(shown, int | float):
        return _same_number(sent, shown)
    if isinstance(sent, dict) and isinstance(shown, dict):
        return sent.keys() == shown.keys() and all(_same_value(item, shown[name]) for name, item in sent.items())
    if isinstance(sent, list) and isinstance(shown, list):
        return len(sent) == len(shown) and all(map(_same_value, sent, shown))
    return type(sent) is type(shown) and sent == shown


def _restore(original: object, shown: object, sent: object) -> object:
    """``sent`` with each part that is as the card showed it taken back from ``original``.

    Dictionary keys are matched by name and the items of lists of one length by position, so one change costs only the
    part it touches. A credential therefore stays at the key or the position it was written at: when the person moves an
    item inside a list and the card shows two credentials alike, the item takes the credential of the position it lands
    on. A list of another length is the person's own edit and a mask inside it cannot be told from text, so it stays as
    sent.
    """
    if _same_value(sent, shown):
        return original
    if isinstance(sent, dict) and isinstance(shown, dict) and isinstance(original, dict):
        return {
            name: _restore(original[name], shown[name], item) if name in original and name in shown else item
            for name, item in sent.items()
        }
    if (
        isinstance(sent, list)
        and isinstance(shown, list)
        and isinstance(original, list)
        and len(sent) == len(shown) == len(original)
    ):
        return [_restore(real, card, typed) for real, card, typed in zip(original, shown, sent, strict=True)]
    return sent


def restore_untouched_args(original_args: Mapping[str, object], edited_args: Mapping[str, object]) -> dict[str, object]:
    """``edited_args`` with each part whose value is what the card showed for it taken back from ``original_args``.

    A key the call did not have, or a part whose value differs from what the card showed, is the person's edit and stays
    as sent. A key the edit leaves out stays out: the edit replaces the arguments as a whole. A value the person types to
    equal the card's own text (a masked credential, an escape) is read as untouched, and so is a number that is the same
    double as the card's: a person cannot write an integer above 2**53 more exactly than the browser holds it.
    """
    shown = redact_for_display(dict(original_args))
    return {
        key: _restore(original_args[key], shown[key], value) if key in original_args and key in shown else value
        for key, value in edited_args.items()
    }
