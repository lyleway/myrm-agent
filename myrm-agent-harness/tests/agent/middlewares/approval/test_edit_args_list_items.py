"""A list item keeps its own credentials wherever the person puts it, and an edited one is read against the card.

The card shows a list of servers with every credential masked, and a client sends the whole list back. An item is known
by the whole of what the card shows for it, so an item the person swaps, copies, moves up by dropping one before it or
appends runs with its own credential even when the card shows two credentials alike (short credentials all read
``***``). An item the person edited is read as the item it now looks like on the card, or else key by key against the
item at its own place: a key as the card shows it there is taken from the call and any other stays as typed, and so
does the whole item when an item that moved took its place. So an edited copy takes the credentials of that place only
when no item that moved took it and the card shows the two credentials alike.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from typing import cast

import pytest

# ruff run from the repository root does not know ``myrm_agent_harness`` as first-party; the split keeps both views.
# isort: split
from myrm_agent_harness.agent.middlewares.approval._edit_args import _fingerprint, _same_value, restore_untouched_args
from myrm_agent_harness.core.security.redact import redact_for_display
from myrm_agent_harness.core.security.redact.nested import MAX_DEPTH

type _Items = list[dict[str, object]]
type _Operation = Callable[[_Items, _Items], tuple[_Items, _Items]]
type _Edit = Callable[[_Items, _Items, int, int], tuple[dict[str, object], dict[str, object], dict[str, object]]]

_URLS = ("https://a.test/", "https://b.test/", "https://c.test/")
# Short credentials all read ``***`` on the card; a token reads as its first six and last four characters.
_KEYS_ALIKE = ("k-one", "k-two", "k-three")
_KEYS_APART = (
    "sk-proj-abcdefghijklmnop123456789",
    "sk-proj-test-zyxwvutsrqponmlkjihgfedcba987654321",
    "sk-proj-test-QWERTYUIOPasdfghjkl9876543210",
)
# The first and the last item read alike on the card; the middle one reads differently from both.
_KEYS_MIXED = (_KEYS_ALIKE[0], _KEYS_APART[0], _KEYS_ALIKE[2])
# The credentials of a call, and how many different masks the card shows for them.
_DISPLAYS = [
    pytest.param(_KEYS_ALIKE, 1, id="cards-alike"),
    pytest.param(_KEYS_MIXED, 2, id="cards-mixed"),
    pytest.param(_KEYS_APART, 3, id="cards-apart"),
]
_NEW_URL = "https://d.test/"
_NEW_ITEM: dict[str, object] = {"url": _NEW_URL, "api_key": "k-typed-by-the-person"}

# What a person does to a list of three items: from the items of the call and the items of the card, the items a client
# sends back and the items that must run.
_OPERATIONS: dict[str, _Operation] = {
    "swap-two": lambda real, card: ([card[1], card[0], card[2]], [real[1], real[0], real[2]]),
    "rotate": lambda real, card: ([card[2], card[0], card[1]], [real[2], real[0], real[1]]),
    "reverse": lambda real, card: ([card[2], card[1], card[0]], [real[2], real[1], real[0]]),
    "drop-the-first-and-append": lambda real, card: ([card[1], card[2], _NEW_ITEM], [real[1], real[2], _NEW_ITEM]),
    "drop-the-middle-and-append": lambda real, card: ([card[0], card[2], _NEW_ITEM], [real[0], real[2], _NEW_ITEM]),
    "copy-the-first-over-the-last": lambda real, card: ([card[0], card[1], dict(card[0])], [real[0], real[1], real[0]]),
}

# Every ordered pair of places: the item a person edits and the other item it is edited towards or copied from.
_PAIRS = [
    pytest.param(place, other, id=f"item-{place}-with-item-{other}")
    for place, other in itertools.permutations(range(len(_URLS)), 2)
]

# What a person does to the item at ``place`` with the item at ``other`` in mind, from the items of the call and the
# items of the card: the item a client sends back, what runs when the card shows the credentials of the two items alike,
# and what runs when it shows them apart.
_EDITS: dict[str, _Edit] = {
    "edit-the-address": lambda real, card, place, other: (
        {**card[place], "url": _NEW_URL},
        {**real[place], "url": _NEW_URL},
        {**real[place], "url": _NEW_URL},
    ),
    # Alike, the whole item now reads like the other one on the card, so it is a copy of the other.
    "edit-to-read-like-the-other": lambda real, card, place, other: (
        {**card[place], "url": card[other]["url"]},
        dict(real[other]),
        {**real[place], "url": real[other]["url"]},
    ),
    # Alike, the payload is the one of editing the address in place, so the credentials stay with the place; apart, the
    # mask the copy carried is not the one the card shows for the place, so it stays as typed.
    "copy-the-other-and-edit-its-address": lambda real, card, place, other: (
        {**card[other], "url": _NEW_URL},
        {**real[place], "url": _NEW_URL},
        {**card[other], "url": _NEW_URL},
    ),
}


def _servers(keys: tuple[str, ...]) -> dict[str, object]:
    """A call whose ``servers`` list holds one item per credential, each at an address of its own."""
    return {"servers": [{"url": url, "api_key": key} for url, key in zip(_URLS, keys, strict=True)]}


def _twins() -> dict[str, object]:
    """A call whose first two items read alike on the card down to their address, and whose third reads differently."""
    return {
        "servers": [
            {"url": _URLS[0], "api_key": _KEYS_ALIKE[0]},
            {"url": _URLS[0], "api_key": _KEYS_ALIKE[1]},
            {"url": _URLS[2], "api_key": _KEYS_ALIKE[2]},
        ]
    }


def _items(args: dict[str, object]) -> _Items:
    return cast("_Items", args["servers"])


def _descend(item: object, levels: int) -> object:
    """The value ``levels`` steps down the ``next`` keys of ``item``."""
    for _ in range(levels):
        item = cast("dict[str, object]", item)["next"]
    return item


def _levels_shown(card_item: object) -> int:
    """How many dictionaries of a ``next`` chain the card shows before it cuts the rest off."""
    levels = 0
    while isinstance(card_item, dict):
        card_item = card_item["next"]
        levels += 1
    return levels


class TestListItemsKeepTheirOwnCredentials:
    @pytest.mark.parametrize(("keys", "distinct_cards"), _DISPLAYS)
    @pytest.mark.parametrize("operation", _OPERATIONS.values(), ids=list(_OPERATIONS))
    def test_an_item_keeps_its_own_credential_wherever_the_person_puts_it(
        self, keys: tuple[str, ...], distinct_cards: int, operation: _Operation
    ) -> None:
        original = _servers(keys)
        card = _items(redact_for_display(original))
        assert len({item["api_key"] for item in card}) == distinct_cards
        sent, expected = operation(_items(original), card)

        assert restore_untouched_args(original, {"servers": sent}) == {"servers": expected}

    @pytest.mark.parametrize(("keys", "distinct_cards"), _DISPLAYS)
    @pytest.mark.parametrize(("place", "other"), _PAIRS)
    @pytest.mark.parametrize("edit", _EDITS.values(), ids=list(_EDITS))
    def test_an_edited_item_is_read_against_the_card_it_looks_like_or_the_place_it_sits_in(
        self, keys: tuple[str, ...], distinct_cards: int, place: int, other: int, edit: _Edit
    ) -> None:
        original = _servers(keys)
        real, card = _items(original), _items(redact_for_display(original))
        assert len({item["api_key"] for item in card}) == distinct_cards
        sent, runs_alike, runs_apart = edit(real, card, place, other)
        alike = card[place]["api_key"] == card[other]["api_key"]

        restored = _items(restore_untouched_args(original, {"servers": [*card[:place], sent, *card[place + 1 :]]}))

        assert restored == [*real[:place], runs_alike if alike else runs_apart, *real[place + 1 :]]

    def test_the_copy_of_an_item_is_not_the_same_object_as_the_item(self) -> None:
        original = _servers(_KEYS_ALIKE)
        card = _items(redact_for_display(original))

        restored = _items(restore_untouched_args(original, {"servers": [card[0], card[1], dict(card[0])]}))

        assert restored[0] == restored[2]
        assert restored[0] is not restored[2]

    def test_a_copy_has_containers_of_its_own_as_far_as_the_card_showed_and_shares_the_rest(self) -> None:
        deep: object = {"tail": [1, 2, 3]}
        for _ in range(MAX_DEPTH + 8):
            deep = {"next": deep}
        original: dict[str, object] = {"servers": [deep, {"url": "https://b.test/", "api_key": "k-two"}]}
        card = _items(redact_for_display(original))
        shown_levels = _levels_shown(card[0])
        assert 0 < shown_levels < MAX_DEPTH

        restored = _items(restore_untouched_args(original, {"servers": [card[0], dict(card[0])]}))

        assert restored[1] == restored[0]
        assert all(_descend(restored[1], level) is not _descend(restored[0], level) for level in range(shown_levels))
        # What the card cut off is shared with the call, so a copy costs no more than what the client sent.
        assert _descend(restored[1], shown_levels) is _descend(restored[0], shown_levels)

    def test_a_copy_has_lists_of_its_own_as_well(self) -> None:
        original: dict[str, object] = {
            "servers": [
                {"url": "https://a.test/", "args": ["--serve", ["--port", "80"]], "api_key": "k-one"},
                {"url": "https://b.test/", "args": ["--serve"], "api_key": "k-two"},
            ]
        }
        card = _items(redact_for_display(original))

        restored = _items(restore_untouched_args(original, {"servers": [card[0], dict(card[0])]}))

        assert restored[1] == restored[0]
        item_args = cast("list[object]", restored[0]["args"])
        copy_args = cast("list[object]", restored[1]["args"])
        assert copy_args is not item_args
        assert copy_args[1] is not item_args[1]

    def test_items_that_read_alike_take_the_first_place_that_is_not_taken_yet(self) -> None:
        original = _twins()
        real, card = _items(original), _items(redact_for_display(original))
        assert card[0] == card[1]

        # The twins cannot be told apart on the card. The one that sits where the card showed a twin keeps that place;
        # the other takes the first place of the twins that is still free.
        restored = _items(restore_untouched_args(original, {"servers": [card[2], card[0], card[1]]}))

        assert restored == [real[2], real[1], real[0]]

    def test_a_copy_of_an_item_that_reads_like_another_is_a_copy_of_the_first_of_them(self) -> None:
        original = _twins()
        real, card = _items(original), _items(redact_for_display(original))

        restored = _items(restore_untouched_args(original, {"servers": [card[0], card[1], dict(card[0])]}))

        assert restored == [real[0], real[1], real[0]]

    def test_an_item_that_moved_and_was_edited_stays_as_typed(self) -> None:
        original = _servers(_KEYS_ALIKE)
        real, card = _items(original), _items(redact_for_display(original))
        edited = {**card[1], "url": "https://b2.test/"}

        restored = restore_untouched_args(original, {"servers": [edited, card[0], card[2]]})

        # The card cannot say whose credential the edited item carries; it keeps the mask, so the call fails where it
        # can be seen, and not with the credential of another server.
        assert restored == {"servers": [edited, real[0], real[2]]}
        assert edited["api_key"] == "***"

    def test_items_that_all_moved_and_were_edited_read_as_edited_in_place(self) -> None:
        original = _servers(_KEYS_ALIKE)
        real, card = _items(original), _items(redact_for_display(original))
        moved_and_edited = [{**card[1], "url": "https://x.test/"}, {**card[0], "url": "https://y.test/"}, card[2]]
        in_place = [{**card[0], "url": "https://x.test/"}, {**card[1], "url": "https://y.test/"}, card[2]]
        # Both readings send the same payload, so nothing can tell them apart; the credentials stay at their places.
        assert moved_and_edited == in_place

        restored = restore_untouched_args(original, {"servers": moved_and_edited})

        assert restored == {
            "servers": [
                {"url": "https://x.test/", "api_key": "k-one"},
                {"url": "https://y.test/", "api_key": "k-two"},
                real[2],
            ]
        }

    def test_reordered_text_comes_back_as_the_call_had_it(self) -> None:
        original: dict[str, object] = {"tags": ["a\u200bb", "a\u200bc", "plain"]}
        shown = cast("list[object]", redact_for_display(original)["tags"])
        assert shown[0] != "a\u200bb"

        restored = restore_untouched_args(original, {"tags": [shown[1], shown[0], shown[2]]})

        assert restored == {"tags": ["a\u200bc", "a\u200bb", "plain"]}

    def test_an_item_nested_far_deeper_than_the_card_can_show_is_taken_as_sent(self) -> None:
        deep: object = "leaf"
        for _ in range(5000):
            deep = [deep]
        original: dict[str, object] = {"tags": ["a", "b"]}

        restored = restore_untouched_args(original, {"tags": ["a", deep]})

        assert cast("list[object]", restored["tags"])[1] is deep

    def test_an_item_that_cannot_be_hashed_is_taken_as_sent(self) -> None:
        original = _servers(_KEYS_ALIKE)
        card = _items(redact_for_display(original))
        # JSON never carries a set, but a caller can hand over any object, and a restore must not raise on it.
        unhashable = {"https://d.test/"}

        restored = restore_untouched_args(original, {"servers": [card[0], card[1], unhashable]})

        assert cast("list[object]", restored["servers"]) == [*_items(original)[:2], unhashable]
        assert cast("list[object]", restored["servers"])[2] is unhashable

    def test_an_item_the_card_cut_at_its_depth_limit_comes_back_whole(self) -> None:
        deep: object = "leaf"
        for _ in range(MAX_DEPTH + 8):
            deep = {"next": deep}
        original: dict[str, object] = {"servers": [deep, {"url": "https://b.test/", "api_key": "k-two"}]}
        shown = redact_for_display(original)
        assert shown != original

        assert restore_untouched_args(original, shown) == original


class TestFingerprint:
    """Items are matched by their fingerprint, so it has to say what ``_same_value`` says."""

    @pytest.mark.parametrize(
        ("one", "other", "same"),
        [
            pytest.param(1, 1.0, True, id="integer-and-float-of-one-value"),
            pytest.param(2**53 + 1, 2**53, True, id="integer-a-browser-rounded"),
            pytest.param(10**400, 10**400, True, id="integer-beyond-the-double-range"),
            pytest.param(10**400, 10**400 + 1, False, id="integers-beyond-the-double-range-apart"),
            pytest.param(True, 1, False, id="true-is-not-one"),
            pytest.param("1.5", 1.5, False, id="text-is-not-a-number"),
            pytest.param(None, "None", False, id="null-is-not-its-text"),
            pytest.param(
                {"a": 1, "b": [1, "x"]}, {"b": [1.0, "x"], "a": 1}, True, id="dictionary-order-does-not-count"
            ),
            pytest.param({"a": 1}, {"a": 1, "b": 1}, False, id="another-set-of-keys"),
            pytest.param([1, 2], [2, 1], False, id="list-order-counts"),
            pytest.param([1], [1, 2], False, id="list-length-counts"),
            pytest.param([[1]], [[True]], False, id="nested-types-count"),
            pytest.param([], {}, False, id="list-is-not-dictionary"),
        ],
    )
    def test_two_values_share_a_fingerprint_exactly_when_they_are_the_same(
        self, one: object, other: object, same: bool
    ) -> None:
        assert _same_value(one, other) is same
        assert (_fingerprint(one) == _fingerprint(other)) is same
