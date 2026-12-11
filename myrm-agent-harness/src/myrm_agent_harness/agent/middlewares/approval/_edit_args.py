"""The arguments an approved edit runs with: what the person changed, laid over what the call asked for.

[INPUT]
- core.security.redact::redact_for_display (POS: the form of a call's arguments the approval card shows, which a client edits and sends back)
- core.security.redact.nested::MAX_DEPTH (POS: how deep the card shows a value, which bounds what an item of the card can be)

[OUTPUT]
- restore_untouched_args: the edited arguments, with every part the person left as the card showed it taken back from the call.

[POS]
The card shows a call's arguments with credentials masked and invisible characters escaped, and neither can be undone.
A client sends the whole shown dictionary back after one change, so every masked credential and every escape would run
in place of the real value. ``_batch_decisions`` and the correction hook restore them before they judge or report an
edit. The restore goes down into dictionaries and equal-length lists, so one changed key inside a nested value costs
only that key. An item of a list is known by the whole of what the card showed for it, so an item the person swaps,
copies or moves up keeps its own credentials even when the card shows two credentials alike. Numbers are compared as
the double a browser holds, so an integer above 2**53 that the card's JSON round trip rounded is still the call's own.
"""

from __future__ import annotations

from collections.abc import Hashable, Mapping

from myrm_agent_harness.core.security.redact import redact_for_display
from myrm_agent_harness.core.security.redact.nested import MAX_DEPTH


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


def _fingerprint(value: object, depth: int = 0) -> Hashable:
    """A hashable stand-in for ``value``: two values have equal stand-ins exactly when ``_same_value`` holds for them.

    The one exception is a NaN, which ``_same_value`` does not call the same as itself and whose stand-in equals itself.
    The card never shows a value nested deeper than ``MAX_DEPTH``, so one that is deeper, like one that cannot be
    hashed, is only ever the same as itself: what a client sends cannot make the walk deeper than the card is.
    """
    if depth > MAX_DEPTH:
        return (object, id(value))
    if isinstance(value, bool):
        return (bool, value)
    if isinstance(value, int | float):
        try:
            return (float, float(value))
        except OverflowError:
            return (int, value)
    if isinstance(value, dict):
        return (dict, frozenset((name, _fingerprint(item, depth + 1)) for name, item in value.items()))
    if isinstance(value, list):
        return (list, tuple(_fingerprint(item, depth + 1) for item in value))
    try:
        hash(value)
    except TypeError:
        return (object, id(value))
    return (type(value), value)


def _detach(original: object, shown: object) -> object:
    """A copy of the containers the card showed of ``original``; what the card cut off stays shared with the call."""
    if isinstance(original, dict) and isinstance(shown, dict):
        return {name: _detach(item, shown[name]) if name in shown else item for name, item in original.items()}
    if isinstance(original, list) and isinstance(shown, list) and len(original) == len(shown):
        return [_detach(item, card) for item, card in zip(original, shown, strict=True)]
    return original


def _restore_items(original: list[object], shown: list[object], sent: list[object]) -> list[object]:
    """The items of ``sent`` with each one that reads on the card like an item of it taken back from ``original``.

    An item is known by the whole of what the card shows for it, so it keeps its own credentials wherever the person
    puts it, even when the card shows two credentials alike: left in place, swapped, copied over another, or moved up
    by dropping one before it. An item the person edited to read like another is read as a copy of that one, because the
    same bytes mean a copy and a copy never pairs a credential with an address the call did not pair it with. Items
    that read alike take the first of their places that is not taken yet. An item the person changed is read key by key
    against the item at its own place, so an edited copy takes the credentials of the place it was put in when the card
    shows the two credentials alike; when it shows them apart, the mask the copy carried stays as typed and the call
    fails where it can be seen. So does an item whose place an item that moved took: nothing then says whose credentials
    it carries.
    """
    cards = [_fingerprint(item) for item in shown]
    typed = [_fingerprint(item) for item in sent]
    places: dict[Hashable, list[int]] = {}
    for place, card in enumerate(cards):
        places.setdefault(card, []).append(place)

    restored = list(sent)
    claimed: set[int] = set()
    moved: list[int] = []
    changed: list[int] = []
    for index, fingerprint in enumerate(typed):
        if fingerprint == cards[index]:
            restored[index] = original[index]
            claimed.add(index)
        elif fingerprint in places:
            moved.append(index)
        else:
            changed.append(index)
    for index in moved:
        candidates = places[typed[index]]
        place = next((candidate for candidate in candidates if candidate not in claimed), candidates[0])
        # A place that is taken again (an item copied) hands out a copy of what the card showed of it: no two items
        # of the result share a container the person could see, and the copy costs no more than the client sent.
        restored[index] = _detach(original[place], shown[place]) if place in claimed else original[place]
        claimed.add(place)
    for index in changed:
        if index not in claimed:
            restored[index] = _restore(original[index], shown[index], sent[index])
    return restored


def _restore(original: object, shown: object, sent: object) -> object:
    """``sent`` with each part that is as the card showed it taken back from ``original``.

    Dictionary keys are matched by name and the items of lists of one length by ``_restore_items``, so one change costs
    only the part it touches. A list of another length is the person's own edit and a mask inside it cannot be told
    from text, so it stays as sent.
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
        return _restore_items(original, shown, sent)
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
