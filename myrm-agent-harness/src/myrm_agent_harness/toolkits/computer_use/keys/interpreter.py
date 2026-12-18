"""Key interpretation: key text in, one canonical combination out, or a refusal that says what to send instead.

[INPUT]
- keys.grammar::split_key_text, lone_operator, shown (POS: the '+'-separated parts of key text and the operator refusal)
- keys.model::KeyCombo, KeyRejection, RejectionKind, MODIFIER_ORDER (POS: the canonical combination and the refusal)
- keys.vocabulary::MODIFIER_ALIASES, MODIFIER_EXITS, KEY_EXITS, resolve_key_name, normalize_name, is_system_key_name
  (POS: the key names, their platform spellings and the keys that act on the machine)
- types::ModifierKey (POS: shared type definitions consumed by all computer_use submodules; type only)
- code_execution.platform::OSType (POS: host OS names; type only)

[OUTPUT]
- interpret_key: key text and platform -> KeyCombo or KeyRejection
- render_for_backend: a KeyCombo as the string the platform's backend takes

[POS]
The one place key text is understood: the vision entry interprets once (`admit_key` then checks the canonical
combination against the block list), and hands the backend the platform's own spelling. Modifiers are folded
(`cmd`, `win`, `super` are `meta`; `option` is `alt`; left and right are one), modifiers and the main key may come
in any order, and a refusal always carries the remedy: a spelling the model can send, a key action per key, or the
tool that fits.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from myrm_agent_harness.toolkits.computer_use.keys.grammar import lone_operator, shown, split_key_text
from myrm_agent_harness.toolkits.computer_use.keys.model import (
    MODIFIER_ORDER,
    KeyCombo,
    KeyRejection,
    RejectionKind,
)
from myrm_agent_harness.toolkits.computer_use.keys.vocabulary import (
    KEY_EXITS,
    MODIFIER_ALIASES,
    MODIFIER_EXITS,
    is_system_key_name,
    normalize_name,
    resolve_key_name,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.platform import OSType
    from myrm_agent_harness.toolkits.computer_use.types import ModifierKey

_PLATFORM_LABELS: dict[OSType, str] = {"macos": "macOS", "windows": "Windows", "linux": "Linux"}
_SUPPORTED_KEYS = (
    "Supported keys: letters, digits, F1-F20, Return, Escape, Tab, space, BackSpace, Delete, Up, Down, Left, Right, "
    "Home, End, Prior (Page_Up), Next (Page_Down), Caps_Lock, the punctuation keys ` - = [ ] \\ ; ' , . / and the "
    "volume keys; join modifiers (ctrl, alt, shift, meta/cmd/win/super) to one key with '+', for example ctrl+shift+t."
)
_SHIFTED_SYMBOLS = frozenset('!@#$%^&*()_{}|:"<>?~')
_NUMERIC_KEYSYM = re.compile(r"\d+|0x[0-9a-f]+|u[0-9a-f]{4,6}")


def _unknown_key(token: str) -> KeyRejection:
    """Why a part is no key, in the order that gives the most specific remedy."""
    name = normalize_name(token)
    quoted = shown(token)
    if any(char.isspace() for char in token):
        return KeyRejection.invalid(
            f"Key part {quoted} lists several keys separated by whitespace.",
            "One key action presses one key or one combination joined with '+'. Name a key without a space "
            "(for example Page_Down), and send a sequence as separate key actions, one per call.",
        )
    if is_system_key_name(token):
        return KeyRejection(
            RejectionKind.SYSTEM_KEY,
            f"Blocked system action key {quoted}.",
            "This key powers off, suspends, locks or logs out the machine and is never sent. "
            "Use the application's own menus or controls instead.",
        )
    if len(token) > 1 and "-" in token:
        return KeyRejection.invalid(
            f"Unknown key name {quoted}: keys are joined with '+', not '-'.",
            "Write the combination with '+', for example cmd+q.",
        )
    if _NUMERIC_KEYSYM.fullmatch(name):
        return KeyRejection.invalid(
            f"Numeric key codes and keysyms ({quoted}) are not accepted.",
            "Use a key name such as Return, F5 or Prior.",
        )
    if name in {"+", "plus"}:
        return KeyRejection.invalid(
            "The plus key cannot be part of a key combination.",
            "Use '=' for the same physical key (for example ctrl+= to zoom in), "
            "or enter the character with action=type.",
        )
    if token in _SHIFTED_SYMBOLS:
        return KeyRejection.invalid(
            f"{quoted} is a shifted symbol, not a key name.",
            "Send the base key with shift (for example shift+1 for '!'), or enter the character with action=type.",
        )
    return KeyRejection.invalid(f"Unknown key name {quoted}.", _SUPPORTED_KEYS)


def interpret_key(text: str, platform: OSType) -> KeyCombo | KeyRejection:
    parts = split_key_text(text)
    if isinstance(parts, KeyRejection):
        return parts
    if (operator := lone_operator(parts)) is not None:
        return operator

    modifiers: set[ModifierKey] = set()
    keys: list[str] = []
    for part in parts:
        if (modifier := MODIFIER_ALIASES.get(normalize_name(part))) is not None:
            modifiers.add(modifier)
        elif (key := resolve_key_name(part)) is not None:
            keys.append(key)
        else:
            return _unknown_key(part)

    if len(keys) > 1:
        return KeyRejection.invalid(
            f"Key combination names more than one non-modifier key ({', '.join(keys)}).",
            "A combination is modifiers plus exactly one key, for example ctrl+shift+t; "
            "send other keys as separate key actions.",
        )
    if keys:
        main = keys[0]
        # A lone capital letter is Shift plus the letter. Beside an explicit modifier the capital is only how the model
        # writes a shortcut: `Ctrl+C` is ctrl+c, and reading it as ctrl+shift+c would press another command.
        if len(parts) == 1 and len(parts[0]) == 1 and parts[0].isupper():
            modifiers.add("shift")
    else:
        # Modifiers only (`alt+shift`): the last of them in the fixed order is the main key.
        main = max(modifiers, key=MODIFIER_ORDER.index)
        modifiers.discard(main)

    if KEY_EXITS[main].on(platform) is None:
        return KeyRejection.invalid(
            f"The key {main!r} does not exist on {_PLATFORM_LABELS[platform]}.",
            "Use the application's own shortcut or control instead.",
        )
    return KeyCombo(frozenset(modifiers), main)


def render_for_backend(combo: KeyCombo, platform: OSType) -> str:
    """The combination as the platform's backend takes it: its own modifier and key names, joined with '+'."""
    key = KEY_EXITS[combo.key].on(platform)
    if key is None:
        raise ValueError(f"Key {combo.key!r} has no spelling on {platform}")
    return "+".join((*(MODIFIER_EXITS[platform][modifier] for modifier in combo.ordered_modifiers), key))
