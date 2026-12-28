"""Key vocabulary: every key name the model may send, and how each platform's input layer spells it.

[INPUT]
- keys.model::MODIFIER_ORDER, KeyCombo (POS: the fixed order modifiers are spelled and pressed in, and the canonical combination)
- types::ModifierKey (POS: shared type definitions consumed by all computer_use submodules; type only)
- code_execution.platform::OSType (POS: host OS names; type only)

[OUTPUT]
- Exits: the spelling of one key on each platform, None where the platform has no such key
- OPERATOR_TOKENS: the printable operators that are characters to type and never key names
- MODIFIER_ALIASES, MODIFIER_EXITS: modifier spellings folded to the four canonical modifiers, and their platform names
- KEY_EXITS, resolve_key_name: the canonical main keys with their platform names, and a token resolved to one
- exit_names: a canonical combination as the names of one platform's input layer, modifiers first
- normalize_name, is_system_key_name: the comparison form of a name, and the keys that act on the machine itself

[POS]
Single source of the key names. Input follows the xdotool keysym spelling (Return and KP_Enter are one key, Prior and
Page_Up are one key, case and underscores carry no meaning); every canonical key lists the name each platform's input
layer takes (macOS `_KEYCODES`, the pyautogui key names on Windows, X11 keysyms on Linux), and a platform without the
key has no exit for it and refuses it. Shifted symbols such as `!` are not keys: they are Shift plus a base key. The
backends take their key names, for a combination and for the modifiers of a pointer action alike, from here.
"""

from __future__ import annotations

import re
import string
from typing import TYPE_CHECKING, NamedTuple

from myrm_agent_harness.toolkits.computer_use.keys.model import MODIFIER_ORDER, KeyCombo

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.code_execution.platform import OSType
    from myrm_agent_harness.toolkits.computer_use.types import ModifierKey

# Sole key tokens that models mistake for "key names" (the calculator pitfall): type them or click the button.
OPERATOR_TOKENS: frozenset[str] = frozenset({"*", "/", "+", "-", "%", "="})


class Exits(NamedTuple):
    """One canonical key as each platform's input layer spells it; None where the platform has no such key."""

    macos: str | None
    windows: str | None
    linux: str | None

    def on(self, platform: OSType) -> str | None:
        match platform:
            case "macos":
                return self.macos
            case "windows":
                return self.windows
            case "linux":
                return self.linux


_MODIFIER_SPELLINGS: dict[ModifierKey, tuple[str, ...]] = {
    "ctrl": ("ctrl", "control"),
    "alt": ("alt", "option", "opt"),
    "shift": ("shift",),
    "meta": ("meta", "cmd", "command", "win", "windows", "super"),
}
# The left and right key of a modifier act as the one modifier: `Control_L`, `AltRight`, `ShiftR`.
_SIDES = ("", "left", "right", "l", "r")

MODIFIER_ALIASES: dict[str, ModifierKey] = {
    f"{spelling}{side}": modifier
    for modifier, spellings in _MODIFIER_SPELLINGS.items()
    for spelling in spellings
    for side in _SIDES
}

MODIFIER_EXITS: dict[OSType, dict[ModifierKey, str]] = {
    "macos": {"ctrl": "ctrl", "alt": "option", "shift": "shift", "meta": "command"},
    "windows": {"ctrl": "ctrl", "alt": "alt", "shift": "shift", "meta": "win"},
    "linux": {"ctrl": "ctrl", "alt": "alt", "shift": "shift", "meta": "super"},
}

# Punctuation of the US layout (the plus key is Shift and the equal key there, but xdotool, pyautogui and the macOS key
# codes all press it as a key of its own); the value is the X11 keysym name, the other platforms take the character.
_PUNCTUATION_KEYSYMS: dict[str, str] = {
    "`": "grave",
    "-": "minus",
    "=": "equal",
    "+": "plus",
    "[": "bracketleft",
    "]": "bracketright",
    "\\": "backslash",
    ";": "semicolon",
    "'": "apostrophe",
    ",": "comma",
    ".": "period",
    "/": "slash",
}

_NAMED_KEYS: dict[str, Exits] = {
    "enter": Exits("return", "enter", "Return"),
    "escape": Exits("escape", "esc", "Escape"),
    "tab": Exits("tab", "tab", "Tab"),
    "space": Exits("space", "space", "space"),
    "backspace": Exits("backspace", "backspace", "BackSpace"),
    "delete": Exits("delete", "delete", "Delete"),
    "up": Exits("up", "up", "Up"),
    "down": Exits("down", "down", "Down"),
    "left": Exits("left", "left", "Left"),
    "right": Exits("right", "right", "Right"),
    "home": Exits("home", "home", "Home"),
    "end": Exits("end", "end", "End"),
    "pageup": Exits("pageup", "pageup", "Prior"),
    "pagedown": Exits("pagedown", "pagedown", "Next"),
    "capslock": Exits("capslock", "capslock", "Caps_Lock"),
    "volumeup": Exits("volumeup", "volumeup", "XF86AudioRaiseVolume"),
    "volumedown": Exits("volumedown", "volumedown", "XF86AudioLowerVolume"),
    "volumemute": Exits("volumemute", "volumemute", "XF86AudioMute"),
    # macOS has no key event for the media and browser keys (they are system-defined events, not virtual keys).
    "playpause": Exits(None, "playpause", "XF86AudioPlay"),
    "nexttrack": Exits(None, "nexttrack", "XF86AudioNext"),
    "prevtrack": Exits(None, "prevtrack", "XF86AudioPrev"),
    "mediastop": Exits(None, "stop", "XF86AudioStop"),
    "browserback": Exits(None, "browserback", "XF86Back"),
    "browserforward": Exits(None, "browserforward", "XF86Forward"),
    "browserrefresh": Exits(None, "browserrefresh", "XF86Refresh"),
    "browserstop": Exits(None, "browserstop", "XF86Stop"),
    "browserhome": Exits(None, "browserhome", "XF86HomePage"),
    "browsersearch": Exits(None, "browsersearch", "XF86Search"),
    "browserfavorites": Exits(None, "browserfavorites", "XF86Favorites"),
}

# Spellings that name a canonical key: the xdotool keysym spelling first, then the names the other platforms use.
_NAMED_ALIASES: dict[str, str] = {
    "return": "enter",
    "kpenter": "enter",
    "esc": "escape",
    "spacebar": "space",
    "del": "delete",
    "prior": "pageup",
    "pgup": "pageup",
    "next": "pagedown",
    "pgdn": "pagedown",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "stop": "mediastop",
    "xf86audioraisevolume": "volumeup",
    "xf86audiolowervolume": "volumedown",
    "xf86audiomute": "volumemute",
    "xf86audioplay": "playpause",
    "xf86audionext": "nexttrack",
    "xf86audioprev": "prevtrack",
    "xf86audiostop": "mediastop",
    "xf86back": "browserback",
    "xf86forward": "browserforward",
    "xf86refresh": "browserrefresh",
    "xf86stop": "browserstop",
    "xf86homepage": "browserhome",
    "xf86search": "browsersearch",
    "xf86favorites": "browserfavorites",
}

KEY_ALIASES: dict[str, str] = {**_NAMED_ALIASES, **{keysym: char for char, keysym in _PUNCTUATION_KEYSYMS.items()}}


def _build_key_exits() -> dict[str, Exits]:
    exits = dict(_NAMED_KEYS)
    exits.update({f"f{number}": Exits(f"f{number}", f"f{number}", f"F{number}") for number in range(1, 21)})
    # A modifier pressed alone, or the last of a chord of modifiers only, is the main key.
    for modifier in MODIFIER_ORDER:
        exits[modifier] = Exits(
            MODIFIER_EXITS["macos"][modifier],
            MODIFIER_EXITS["windows"][modifier],
            MODIFIER_EXITS["linux"][modifier],
        )
    exits.update({char: Exits(char, char, char) for char in string.ascii_lowercase + string.digits})
    exits.update({char: Exits(char, char, keysym) for char, keysym in _PUNCTUATION_KEYSYMS.items()})
    return exits


# Canonical main key -> its name on each platform. A single-character key is its own canonical name.
KEY_EXITS: dict[str, Exits] = _build_key_exits()

# Keys that power off, suspend, lock or log out the machine (xdotool and the Windows key table both accept them), and
# every XF86 keysym the vocabulary does not name: the volume, media and browser keys above are the XF86 ones kept.
_SYSTEM_KEY_NAMES = frozenset(
    {
        "power",
        "poweroff",
        "powerdown",
        "logoff",
        "logout",
        "sleep",
        "suspend",
        "hibernate",
        "standby",
        "wakeup",
        "screensaver",
        "terminateserver",
    }
)
_SYSTEM_KEY_PATTERN = re.compile(r"xf86.*|switchvt\d+")


def normalize_name(token: str) -> str:
    """The comparison form of a named key: case and underscores carry no meaning (`Page_Down` is `pagedown`)."""
    return token.lower().replace("_", "")


def resolve_key_name(token: str) -> str | None:
    """The canonical main key a token names, or None when the vocabulary has no such key."""
    if len(token) == 1:
        char = token.lower()
        return char if char in KEY_EXITS else None
    name = normalize_name(token)
    if (canonical := KEY_ALIASES.get(name)) is not None:
        return canonical
    # Stripping underscores must not turn a longer token into a one-character key (`_a`).
    return name if len(name) > 1 and name in KEY_EXITS else None


def exit_names(combo: KeyCombo, platform: OSType) -> tuple[str, ...]:
    """The names a platform's input layer takes for a combination: its modifiers in the fixed order, then the key.

    Raises ValueError for a key the platform has no spelling for, which the interpreter has already refused for it.
    """
    exits = KEY_EXITS.get(combo.key)
    key = exits.on(platform) if exits is not None else None
    if key is None:
        raise ValueError(f"Key {combo.key!r} has no spelling on {platform}")
    return (*(MODIFIER_EXITS[platform][modifier] for modifier in combo.ordered_modifiers), key)


def is_system_key_name(token: str) -> bool:
    name = normalize_name(token)
    return name in _SYSTEM_KEY_NAMES or _SYSTEM_KEY_PATTERN.fullmatch(name) is not None
