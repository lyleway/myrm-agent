"""The block list of the vision key action: the chords that are never sent, one table per platform.

[INPUT]
- keys.model::KeyCombo (POS: the canonical combination)
- types::ModifierKey (POS: shared type definitions consumed by all computer_use submodules; type only)
- code_execution.platform::OSType (POS: host OS names; type only)

[OUTPUT]
- BLOCKED_COMBINATIONS: the table of each platform, as canonical combinations
- blocked_combination: a canonical combination and a platform -> the table entry that blocks it, or None

[POS]
Policy leaf of the keys package. An entry blocks every combination that has its main key and all of its modifiers,
so one more modifier (`cmd+option+shift+backspace`) never gets past `cmd+shift+backspace`. The tables hold the chords
that lock the screen, log out, force-quit, empty the Trash or delete past it, close the window in front, or reach the
system's own dialogs and consoles: `ctrl+alt+delete` and `ctrl+alt+backspace` on every platform, `meta+l` on Windows
and Linux, `ctrl+alt+l` and the `ctrl+alt+f1` to `f12` console switches on Linux. Quitting an application (`cmd+q`,
`ctrl+q`) is not on them: that application has already passed the application approval. A system action key (power,
sleep, log out) is refused by the vocabulary and has no entry here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.computer_use.keys.model import KeyCombo

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.platform import OSType
    from myrm_agent_harness.toolkits.computer_use.types import ModifierKey


def _chord(key: str, *modifiers: ModifierKey) -> KeyCombo:
    return KeyCombo(frozenset(modifiers), key)


_EVERYWHERE: tuple[KeyCombo, ...] = (
    _chord("q", "meta", "ctrl"),  # locks the screen on macOS
    _chord("q", "meta", "shift"),  # logs out on macOS
    _chord("escape", "meta", "alt"),  # opens Force Quit on macOS
    _chord("backspace", "meta", "shift"),  # empties the Trash on macOS
    _chord("delete", "meta", "shift"),
    _chord("backspace", "meta", "alt"),
    _chord("delete", "ctrl", "alt"),  # the secure attention sequence on Windows, the logout dialog on Linux
    _chord("backspace", "ctrl", "alt"),  # stops the X server
    _chord("f4", "alt"),  # closes the window in front
)
# Locks Windows and most Linux desktops; on macOS the same keys are the address bar of a browser.
_LOCK_OUTSIDE_MACOS = _chord("l", "meta")

BLOCKED_COMBINATIONS: dict[OSType, tuple[KeyCombo, ...]] = {
    "macos": _EVERYWHERE,
    "windows": (*_EVERYWHERE, _LOCK_OUTSIDE_MACOS),
    "linux": (
        *_EVERYWHERE,
        _LOCK_OUTSIDE_MACOS,
        _chord("l", "ctrl", "alt"),  # locks the screen on common Linux desktops
        *(_chord(f"f{number}", "ctrl", "alt") for number in range(1, 13)),  # switch to a text console
    ),
}


def blocked_combination(combo: KeyCombo, platform: OSType) -> KeyCombo | None:
    """The first entry of the platform's table that *combo* holds: the entry's main key and all of its modifiers."""
    for entry in BLOCKED_COMBINATIONS[platform]:
        if entry.key == combo.key and entry.modifiers <= combo.modifiers:
            return entry
    return None
