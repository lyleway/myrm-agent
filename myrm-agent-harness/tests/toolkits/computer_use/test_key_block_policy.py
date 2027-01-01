"""The key block list: the table of each platform, containment matching, and the admission of key text.

Covers:
- BLOCKED_COMBINATIONS: the chords of each platform, spelled canonically and reachable through the interpreter
- blocked_combination: an extra modifier still hits; order and spelling do not matter; `meta+l` and the Linux console
  chords are scoped to the platforms where they act; everyday shortcuts, `cmd+q` included, pass
- every modifier subset times every key name of a platform agrees with the table
- admit_key: the combination that may be sent, or the refusal with its reply, its audit decision and a reason that
  holds none of the key text

Key text interpretation is covered in test_key_interpreter.py; the entry that audits a refusal in
test_key_press_operator_gate.py.
"""

from __future__ import annotations

from itertools import combinations
from typing import get_args

import pytest

from myrm_agent_harness.toolkits.code_execution.platform import OSType
from myrm_agent_harness.toolkits.computer_use.keys import (
    KeyCombo,
    KeyRefusal,
    KeyRejection,
    RejectionKind,
    admit_key,
    interpret_key,
)
from myrm_agent_harness.toolkits.computer_use.keys.admission import KeyDecision
from myrm_agent_harness.toolkits.computer_use.keys.blocking import BLOCKED_COMBINATIONS, blocked_combination
from myrm_agent_harness.toolkits.computer_use.keys.model import MODIFIER_ORDER
from myrm_agent_harness.toolkits.computer_use.keys.vocabulary import KEY_EXITS
from myrm_agent_harness.toolkits.computer_use.types import ModifierKey

_PLATFORMS: tuple[OSType, ...] = ("macos", "windows", "linux")

_EVERYWHERE = frozenset(
    {
        "meta+ctrl+q",
        "meta+shift+q",
        "meta+alt+escape",
        "meta+shift+backspace",
        "meta+shift+delete",
        "meta+alt+backspace",
        "ctrl+alt+delete",
        "ctrl+alt+backspace",
        "alt+f4",
    }
)
_LINUX_CONSOLES = frozenset({"ctrl+alt+l", *(f"ctrl+alt+f{number}" for number in range(1, 13))})
_TABLES: dict[OSType, frozenset[str]] = {
    "macos": _EVERYWHERE,
    "windows": _EVERYWHERE | {"meta+l"},
    "linux": _EVERYWHERE | {"meta+l"} | _LINUX_CONSOLES,
}
_MODIFIER_SUBSETS: tuple[frozenset[ModifierKey], ...] = tuple(
    frozenset(chosen) for size in range(len(MODIFIER_ORDER) + 1) for chosen in combinations(MODIFIER_ORDER, size)
)


def _entries_hit(text: str, platform: OSType = "macos") -> str | None:
    """The spelling of the table entry that blocks *text* on *platform*, or None."""
    combo = interpret_key(text, platform)
    assert isinstance(combo, KeyCombo), combo
    entry = blocked_combination(combo, platform)
    return entry.spelling if entry is not None else None


class TestTables:
    def test_the_platforms_under_test_are_every_platform_there_is(self) -> None:
        """A platform added to `OSType` fails here until its table and its expected chords exist."""
        assert set(_PLATFORMS) == set(get_args(OSType)) == set(BLOCKED_COMBINATIONS) == set(_TABLES)

    @pytest.mark.parametrize("platform", _PLATFORMS)
    def test_each_platform_holds_exactly_its_documented_chords(self, platform: OSType) -> None:
        spellings = [entry.spelling for entry in BLOCKED_COMBINATIONS[platform]]

        assert sorted(spellings) == sorted(_TABLES[platform])

    @pytest.mark.parametrize("platform", _PLATFORMS)
    def test_every_entry_is_a_combination_the_interpreter_returns(self, platform: OSType) -> None:
        """An entry the interpreter can never return, a misspelt key name for one, would block nothing."""
        for entry in BLOCKED_COMBINATIONS[platform]:
            assert interpret_key(entry.spelling, platform) == entry


class TestContainment:
    @pytest.mark.parametrize(
        ("text", "entries"),
        [
            ("cmd+option+shift+backspace", {"meta+shift+backspace", "meta+alt+backspace"}),
            ("cmd+ctrl+shift+q", {"meta+ctrl+q", "meta+shift+q"}),
            ("cmd+ctrl+alt+q", {"meta+ctrl+q"}),
            ("cmd+option+shift+q", {"meta+shift+q"}),
            ("ctrl+alt+shift+delete", {"ctrl+alt+delete"}),
            ("alt+shift+f4", {"alt+f4"}),
        ],
    )
    def test_an_extra_modifier_still_hits_an_entry_it_extends(self, text: str, entries: set[str]) -> None:
        assert _entries_hit(text) in entries

    @pytest.mark.parametrize(
        "text", ["cmd+shift", "cmd+backspace", "shift+backspace", "ctrl+alt", "cmd+shift+w", "alt+f3"]
    )
    def test_a_part_of_an_entry_or_another_key_does_not_hit(self, text: str) -> None:
        assert _entries_hit(text) is None

    @pytest.mark.parametrize(
        "text", ["shift+cmd+q", "q+shift+cmd", "Command+Shift+Q", "super+shift+q", "win+shift+q", "META+SHIFT+q"]
    )
    def test_order_and_spelling_do_not_change_the_verdict(self, text: str) -> None:
        assert _entries_hit(text) == "meta+shift+q"

    @pytest.mark.parametrize(
        "text", ["command+optionleft+backspace", "Command+Option+Backspace", "super+alt+BackSpace"]
    )
    def test_left_and_right_variants_fold_into_the_entry(self, text: str) -> None:
        assert _entries_hit(text) == "meta+alt+backspace"


class TestPlatformScope:
    @pytest.mark.parametrize("text", ["cmd+l", "win+l", "super+l", "meta+l", "windows+l"])
    def test_the_lock_chord_is_blocked_only_where_it_locks_the_screen(self, text: str) -> None:
        assert _entries_hit(text, "macos") is None
        assert _entries_hit(text, "windows") == "meta+l"
        assert _entries_hit(text, "linux") == "meta+l"

    @pytest.mark.parametrize("text", ["ctrl+alt+l", "ctrl+alt+F1", "ctrl+alt+F2", "ctrl+alt+F12", "ctrl+alt+shift+F5"])
    def test_the_console_and_lock_chords_are_blocked_on_linux_only(self, text: str) -> None:
        assert _entries_hit(text, "linux") is not None
        assert _entries_hit(text, "macos") is None
        assert _entries_hit(text, "windows") is None

    def test_only_the_first_twelve_function_keys_switch_consoles(self) -> None:
        assert _entries_hit("ctrl+alt+F13", "linux") is None

    @pytest.mark.parametrize("platform", _PLATFORMS)
    @pytest.mark.parametrize(
        "text",
        [
            "control+command+q",
            "shift+command+q",
            "shift+command+delete",
            "shift+command+backspace",
            "option+command+esc",
            "option+shift+command+delete",
            "option+shift+command+backspace",
        ],
    )
    def test_the_system_level_chords_of_the_apple_shortcut_page_are_blocked(self, text: str, platform: OSType) -> None:
        assert _entries_hit(text, platform) is not None

    @pytest.mark.parametrize("platform", _PLATFORMS)
    @pytest.mark.parametrize(
        "text",
        [
            "cmd+q",
            "ctrl+q",
            "alt+Tab",
            "ctrl+/",
            "cmd+c",
            "cmd+v",
            "cmd+s",
            "cmd+w",
            "cmd+space",
            "cmd+backspace",
            "ctrl+c",
            "ctrl+z",
            "ctrl+shift+t",
            "ctrl+alt+t",
            "cmd+shift+z",
            "Return",
            "Escape",
        ],
    )
    def test_everyday_shortcuts_pass_on_every_platform(self, text: str, platform: OSType) -> None:
        assert _entries_hit(text, platform) is None


class TestEveryModifierSubsetOfEveryKey:
    @pytest.mark.parametrize("platform", _PLATFORMS)
    def test_the_matcher_agrees_with_the_entries_expanded_by_every_extra_modifier(self, platform: OSType) -> None:
        """The oracle expands each entry by every superset of its modifiers; the matcher tests containment instead."""
        held = {
            (entry.modifiers | extra, entry.key)
            for entry in BLOCKED_COMBINATIONS[platform]
            for extra in _MODIFIER_SUBSETS
        }
        keys = [key for key, exits in KEY_EXITS.items() if exits.on(platform) is not None]

        for key in keys:
            for modifiers in _MODIFIER_SUBSETS:
                blocked = blocked_combination(KeyCombo(modifiers, key), platform) is not None
                assert blocked == ((modifiers, key) in held), (platform, sorted(modifiers), key)


_REFUSALS: tuple[tuple[str, RejectionKind, KeyDecision, str], ...] = (
    ("logout", RejectionKind.SYSTEM_KEY, "DESKTOP_KEY_BLOCKED", "System action key"),
    ("*", RejectionKind.OPERATOR, "DESKTOP_KEY_REJECTED", "Lone printable operator as key text"),
    ("Hyper+Foo", RejectionKind.INVALID, "DESKTOP_KEY_REJECTED", "Key text outside the key grammar or vocabulary"),
)
_CLOSED_REASONS = frozenset(reason for _text, _kind, _decision, reason in _REFUSALS)


class TestAdmitKey:
    def test_a_combination_that_may_be_sent_comes_back_canonical(self) -> None:
        assert admit_key("Ctrl+C", "linux") == KeyCombo(frozenset({"ctrl"}), "c")

    def test_a_blocked_combination_is_refused_as_a_safety_matter(self) -> None:
        assert admit_key("Command+Shift+Q", "macos") == KeyRefusal(
            "Safety: Blocked dangerous key combination: meta+shift+q",
            "DESKTOP_KEY_BLOCKED",
            "Key combination on the block list: meta+shift+q",
        )

    def test_the_reply_names_the_combination_sent_and_the_reason_the_entry_it_hit(self) -> None:
        assert admit_key("ctrl+alt+shift+delete", "linux") == KeyRefusal(
            "Safety: Blocked dangerous key combination: ctrl+alt+shift+delete",
            "DESKTOP_KEY_BLOCKED",
            "Key combination on the block list: ctrl+alt+delete",
        )

    @pytest.mark.parametrize(("text", "kind", "decision", "reason"), _REFUSALS)
    def test_a_refusal_of_the_interpreter_is_audited_by_its_kind(
        self, text: str, kind: RejectionKind, decision: KeyDecision, reason: str
    ) -> None:
        rejection = interpret_key(text, "linux")
        assert isinstance(rejection, KeyRejection)
        assert rejection.kind is kind

        assert admit_key(text, "linux") == KeyRefusal(rejection.reply(), decision, reason)

    def test_every_kind_of_refusal_has_a_case(self) -> None:
        assert {kind for _text, kind, _decision, _reason in _REFUSALS} == set(RejectionKind)

    @pytest.mark.parametrize("platform", _PLATFORMS)
    @pytest.mark.parametrize(
        "text",
        [
            "rm -rf / password=hunter2",
            "ctrl+alt+hunter2",
            "cmd+shift+q hunter2",
            "logout hunter2",
            "hunter2*",
            "\x07\x1b[31mhunter2",
            "hunter2" * 400,
            "ctrl+shift+" + "x" * 300,
            "cmd+ctrl+shift+q",
            "cmd+option+shift+backspace",
            "XF86PowerOff",
        ],
    )
    def test_the_reason_is_a_closed_phrase_or_a_table_entry_never_the_key_text(
        self, text: str, platform: OSType
    ) -> None:
        refusal = admit_key(text, platform)

        assert isinstance(refusal, KeyRefusal)
        assert refusal.decision in {"DESKTOP_KEY_BLOCKED", "DESKTOP_KEY_REJECTED"}
        entry = refusal.reason.removeprefix("Key combination on the block list: ")
        assert refusal.reason in _CLOSED_REASONS or entry in _TABLES[platform]
