"""Key interpretation: key text becomes one canonical combination per platform, or a refusal that says what to send.

Covers:
- the acceptance table: Return, F5, cmd+q, ctrl+c, ctrl+/, Prior as the canonical combination and as each platform's
  key names
- folding: modifier spellings, key spellings, case, order, spaces around '+', a lone capital against a capital beside
  a modifier, chords of modifiers only
- grammar and vocabulary refusals, each with a remedy; the operator refusal (wording unchanged) and the combinations
  it lets through, the plus key among them; system action keys; the volume, media and browser keys kept; keys a
  platform does not have
- every key name a platform's input layer is handed reads back as the same combination
"""

from __future__ import annotations

from itertools import combinations

import pytest

from myrm_agent_harness.toolkits.code_execution.platform import OSType
from myrm_agent_harness.toolkits.computer_use.keys import (
    KeyCombo,
    KeyRejection,
    RejectionKind,
    exit_names,
    interpret_key,
    operator_rejection,
)
from myrm_agent_harness.toolkits.computer_use.keys.model import MODIFIER_ORDER
from myrm_agent_harness.toolkits.computer_use.keys.vocabulary import KEY_EXITS, OPERATOR_TOKENS
from myrm_agent_harness.toolkits.computer_use.types import ModifierKey

_PLATFORMS: tuple[OSType, ...] = ("macos", "windows", "linux")


def _combo(text: str, platform: OSType = "linux") -> KeyCombo:
    result = interpret_key(text, platform)
    assert isinstance(result, KeyCombo), result
    return result


def _rejection(text: str, platform: OSType = "linux") -> KeyRejection:
    result = interpret_key(text, platform)
    assert isinstance(result, KeyRejection), result
    return result


class TestAcceptanceTable:
    @pytest.mark.parametrize(
        ("text", "canonical", "macos", "windows", "linux"),
        [
            ("Return", "enter", ("return",), ("enter",), ("Return",)),
            ("F5", "f5", ("f5",), ("f5",), ("F5",)),
            ("cmd+q", "meta+q", ("command", "q"), ("win", "q"), ("super", "q")),
            ("ctrl+c", "ctrl+c", ("ctrl", "c"), ("ctrl", "c"), ("ctrl", "c")),
            ("ctrl+/", "ctrl+/", ("ctrl", "/"), ("ctrl", "/"), ("ctrl", "slash")),
            ("ctrl+shift+t", "ctrl+shift+t", ("ctrl", "shift", "t"), ("ctrl", "shift", "t"), ("ctrl", "shift", "t")),
            ("Prior", "pageup", ("pageup",), ("pageup",), ("Prior",)),
        ],
    )
    def test_canonical_combination_and_platform_names(
        self,
        text: str,
        canonical: str,
        macos: tuple[str, ...],
        windows: tuple[str, ...],
        linux: tuple[str, ...],
    ) -> None:
        names: tuple[tuple[OSType, tuple[str, ...]], ...] = (("macos", macos), ("windows", windows), ("linux", linux))
        for platform, platform_names in names:
            combo = _combo(text, platform)
            assert combo.spelling == canonical
            assert exit_names(combo, platform) == platform_names

    def test_modifiers_are_spelled_in_a_fixed_order(self) -> None:
        assert _combo("shift+alt+ctrl+cmd+x").spelling == "meta+ctrl+alt+shift+x"


class TestFolding:
    @pytest.mark.parametrize(
        "name",
        ["cmd", "command", "win", "windows", "super", "meta", "Super_L", "Meta_R", "CommandLeft", "WinRight", "cmdL"],
    )
    def test_meta_spellings(self, name: str) -> None:
        assert _combo(f"{name}+q") == KeyCombo(frozenset({"meta"}), "q")

    @pytest.mark.parametrize("name", ["alt", "option", "opt", "Alt_L", "AltRight", "OptionLeft"])
    def test_alt_spellings(self, name: str) -> None:
        assert _combo(f"{name}+x") == KeyCombo(frozenset({"alt"}), "x")

    @pytest.mark.parametrize("name", ["ctrl", "control", "Control_L", "ctrl_r", "CtrlLeft"])
    def test_ctrl_spellings(self, name: str) -> None:
        assert _combo(f"{name}+x") == KeyCombo(frozenset({"ctrl"}), "x")

    @pytest.mark.parametrize("name", ["shift", "Shift_L", "shiftright", "SHIFT"])
    def test_shift_spellings(self, name: str) -> None:
        assert _combo(f"{name}+x") == KeyCombo(frozenset({"shift"}), "x")

    @pytest.mark.parametrize(
        ("names", "canonical"),
        [
            (["Return", "KP_Enter", "enter", "ENTER"], "enter"),
            (["Prior", "Page_Up", "PageUp", "pgup"], "pageup"),
            (["Next", "Page_Down", "pagedown", "PgDn"], "pagedown"),
            (["Escape", "Esc", "ESCAPE"], "escape"),
            (["Delete", "Del"], "delete"),
            (["BackSpace", "backspace"], "backspace"),
            (["Up", "ArrowUp"], "up"),
            (["space", "Spacebar"], "space"),
            (["grave", "`"], "`"),
        ],
    )
    def test_key_spellings(self, names: list[str], canonical: str) -> None:
        for name in names:
            assert _combo(name) == KeyCombo(frozenset(), canonical), name

    @pytest.mark.parametrize(
        ("names", "canonical"),
        [(["slash", "/"], "/"), (["minus", "-"], "-"), (["equal", "="], "="), (["comma", ","], ",")],
    )
    def test_punctuation_keys_by_keysym_name_or_character(self, names: list[str], canonical: str) -> None:
        for name in names:
            assert _combo(f"ctrl+{name}") == KeyCombo(frozenset({"ctrl"}), canonical), name

    def test_order_does_not_matter(self) -> None:
        assert _combo("q+shift+cmd") == _combo("shift+cmd+q")

    @pytest.mark.parametrize(
        ("text", "modifiers"),
        [
            ("ctrl++", {"ctrl"}),
            ("ctrl+plus", {"ctrl"}),
            ("Ctrl+Plus", {"ctrl"}),
            ("cmd + +", {"meta"}),
            ("ctrl+ +", {"ctrl"}),
            ("shift+cmd++", {"shift", "meta"}),
            ("plus+ctrl", {"ctrl"}),
        ],
    )
    def test_the_plus_key_is_the_main_key_of_a_combination(self, text: str, modifiers: set[ModifierKey]) -> None:
        for platform in _PLATFORMS:
            assert _combo(text, platform) == KeyCombo(frozenset(modifiers), "+"), (text, platform)

    def test_the_plus_key_has_a_name_on_every_platform(self) -> None:
        combo = _combo("ctrl++")

        assert exit_names(combo, "macos") == ("ctrl", "+")
        assert exit_names(combo, "windows") == ("ctrl", "+")
        assert exit_names(combo, "linux") == ("ctrl", "plus")

    def test_spaces_around_plus_and_at_the_ends(self) -> None:
        assert _combo("  ctrl  +  shift  +  t \n") == KeyCombo(frozenset({"ctrl", "shift"}), "t")

    def test_function_keys_to_f20(self) -> None:
        assert _combo("f20").key == "f20"
        assert _rejection("F21").kind is RejectionKind.INVALID

    def test_a_lone_capital_letter_is_shift_and_the_letter(self) -> None:
        assert _combo("A") == KeyCombo(frozenset({"shift"}), "a")

    @pytest.mark.parametrize("text", ["ctrl+C", "Ctrl+Q", "CMD+Q", "alt+X"])
    def test_a_capital_beside_a_modifier_is_not_shift(self, text: str) -> None:
        """`Ctrl+C` is the copy shortcut; reading it as ctrl+shift+c would press another command."""
        assert "shift" not in _combo(text).modifiers

    def test_a_named_key_in_capitals_is_not_shift(self) -> None:
        assert _combo("RETURN") == KeyCombo(frozenset(), "enter")
        assert _combo("F5") == KeyCombo(frozenset(), "f5")

    def test_a_modifier_pressed_alone_is_the_main_key(self) -> None:
        assert _combo("Shift") == KeyCombo(frozenset(), "shift")
        assert _combo("win") == KeyCombo(frozenset(), "meta")

    def test_a_chord_of_modifiers_has_one_spelling(self) -> None:
        assert _combo("alt+shift") == _combo("shift+alt") == KeyCombo(frozenset({"alt"}), "shift")
        assert _combo("ctrl+alt+shift+meta") == KeyCombo(frozenset({"meta", "ctrl", "alt"}), "shift")


class TestRefusals:
    @pytest.mark.parametrize(
        ("text", "remedy"),
        [
            ("", "Send one key such as Return"),
            ("   \n", "Send one key such as Return"),
            ("a" * 257, "Send one key such as Return"),
            ("ctrl+", "single '+' signs"),
            ("+c", "single '+' signs"),
            ("ctrl++c", "single '+' signs"),
            ("ctrl+++", "single '+' signs"),
            ("++", "single '+' signs"),
            ("ctrl+\x01", "plain ASCII key names"),
            ("ctrl+c\x00", "plain ASCII key names"),
            ("\uff51", "plain ASCII key names"),
            ("ctrl\uff0bc", "plain ASCII key names"),
            ("ctrl+\u200bc", "plain ASCII key names"),
            ("ctrl+shift+alt+meta+x+y", "at most four modifiers"),
            ("cmd-q", "for example ctrl+shift+t"),
            ("ctrl-shift-t", "for example ctrl+shift+t"),
            ("Return Tab", "separate key actions, one per call"),
            ("Return\tTab", "separate key actions, one per call"),
            ("page down", "Page_Down"),
            ("a+b", "exactly one key"),
            ("ctrl+a+b", "exactly one key"),
            ("65", "Use a key name"),
            ("0x41", "Use a key name"),
            ("U20AC", "Use a key name"),
            ("ctrl+!", "base key with shift"),
            ("@", "base key with shift"),
            ("Foo", "Supported keys"),
            ("insert", "Supported keys"),
            ("KP_5", "Supported keys"),
            ("_a", "Supported keys"),
        ],
    )
    def test_invalid_text_is_refused_with_its_remedy(self, text: str, remedy: str) -> None:
        for platform in _PLATFORMS:
            rejection = _rejection(text, platform)
            assert rejection.kind is RejectionKind.INVALID
            assert remedy in rejection.remedy
            assert rejection.reply().startswith("Error: ")
            assert f"[REMEDY_HINT: {rejection.remedy}]" in rejection.reply()

    def test_a_long_text_is_quoted_with_a_bound(self) -> None:
        rejection = _rejection("ctrl+" + "z" * 100 + "+")
        assert "z" * 100 not in rejection.message
        assert len(rejection.message) < 200

    def test_a_key_the_platform_does_not_have_is_refused_on_it_only(self) -> None:
        rejection = _rejection("browserback", "macos")
        assert rejection.kind is RejectionKind.INVALID
        assert "does not exist on macOS" in rejection.message
        assert _combo("browserback", "windows").key == "browserback"
        assert _combo("browserback", "linux").key == "browserback"


class TestOperatorRefusal:
    _MESSAGE = (
        "Rejected printable operator {token!r} as a key name. "
        "Use desktop_vision_tool action=type (or desktop_interact_tool type/set_value), "
        "or click the matching calculator/@dref button via desktop_interact_tool."
    )
    _REMEDY_HINT = (
        "[REMEDY_HINT: Printable operators are not keyboard key names. "
        "Use action=type to enter the character, or desktop_interact_tool "
        "to click the calculator/@dref button.]"
    )

    @pytest.mark.parametrize("token", ["*", "/", "+", "-", "%", "="])
    def test_lone_operator_is_refused_with_the_unchanged_wording(self, token: str) -> None:
        for text in (token, f" {token} "):
            rejection = _rejection(text)
            assert rejection.kind is RejectionKind.OPERATOR
            assert rejection.message == self._MESSAGE.format(token=token)
            assert rejection.reply() == f"Safety: {self._MESSAGE.format(token=token)}\n{self._REMEDY_HINT}"

    @pytest.mark.parametrize("text", ["ctrl+/", "cmd+-", "ctrl+=", "ctrl+shift+-", "alt+/"])
    def test_an_operator_beside_a_modifier_is_a_shortcut(self, text: str) -> None:
        assert isinstance(interpret_key(text, "macos"), KeyCombo)

    def test_shifted_operators_beside_a_modifier_are_not_key_names(self) -> None:
        assert _rejection("ctrl+*").kind is RejectionKind.INVALID

    @pytest.mark.parametrize("name", ["slash", "minus", "equal", "plus", "Plus"])
    def test_a_lone_operator_by_its_keysym_name_is_the_same_refusal(self, name: str) -> None:
        rejection = _rejection(name)
        assert rejection.kind is RejectionKind.OPERATOR
        assert rejection.message == self._MESSAGE.format(token=name)

    def test_operator_rejection_is_platform_free_and_only_for_a_lone_operator(self) -> None:
        refusal = operator_rejection("*")
        assert refusal is not None
        assert refusal == _rejection("*", "macos") == _rejection("*", "windows")
        for text in ("ctrl+/", "Return", "", "*+", "cmd-q", "a"):
            assert operator_rejection(text) is None


class TestSystemActionKeys:
    @pytest.mark.parametrize(
        "text",
        [
            "XF86PowerOff",
            "XF86Sleep",
            "XF86LogOff",
            "XF86Suspend",
            "XF86Hibernate",
            "XF86WakeUp",
            "XF86ScreenSaver",
            "XF86Eject",
            "XF86Mail",
            "Terminate_Server",
            "Switch_VT_3",
            "sleep",
            "Power",
            "poweroff",
            "powerdown",
            "logoff",
            "logout",
            "suspend",
            "hibernate",
            "standby",
            "wakeup",
            "screensaver",
            "ctrl+alt+XF86PowerOff",
        ],
    )
    def test_refused_on_every_platform_as_a_safety_matter(self, text: str) -> None:
        for platform in _PLATFORMS:
            rejection = _rejection(text, platform)
            assert rejection.kind is RejectionKind.SYSTEM_KEY
            assert rejection.reply().startswith("Safety: Blocked system action key ")

    @pytest.mark.parametrize(
        ("text", "canonical", "linux"),
        [
            ("XF86AudioRaiseVolume", "volumeup", "XF86AudioRaiseVolume"),
            ("volumedown", "volumedown", "XF86AudioLowerVolume"),
            ("XF86AudioMute", "volumemute", "XF86AudioMute"),
            ("XF86AudioPlay", "playpause", "XF86AudioPlay"),
            ("nexttrack", "nexttrack", "XF86AudioNext"),
            ("XF86Back", "browserback", "XF86Back"),
            ("browserrefresh", "browserrefresh", "XF86Refresh"),
        ],
    )
    def test_the_volume_media_and_browser_keys_are_kept(self, text: str, canonical: str, linux: str) -> None:
        combo = _combo(text, "linux")
        assert combo.key == canonical
        assert exit_names(combo, "linux") == (linux,)
        assert _combo(text, "windows").key == canonical

    def test_volume_keys_exist_on_macos(self) -> None:
        assert exit_names(_combo("XF86AudioRaiseVolume", "macos"), "macos") == ("volumeup",)


class TestEveryKeyNameReadsBack:
    """The key names a platform's input layer is handed, joined with '+', must interpret on that platform as the
    combination they came from: a name the vocabulary hands out is a name the model can send."""

    @pytest.mark.parametrize("platform", _PLATFORMS)
    def test_round_trip_of_every_modifier_set_and_key(self, platform: OSType) -> None:
        checked = 0
        for key, exits in KEY_EXITS.items():
            if exits.on(platform) is None:
                continue
            # A modifier as the main key stands behind the modifiers that precede it in the fixed order.
            allowed = MODIFIER_ORDER[: MODIFIER_ORDER.index(key)] if key in MODIFIER_ORDER else MODIFIER_ORDER
            # A printable operator alone is refused by design, so it is only read back beside a modifier.
            fewest = 1 if key in OPERATOR_TOKENS else 0
            for size in range(fewest, len(allowed) + 1):
                for modifiers in combinations(allowed, size):
                    combo = KeyCombo(frozenset(modifiers), key)
                    assert _combo("+".join(exit_names(combo, platform)), platform) == combo, combo.spelling
                    checked += 1
        assert checked > 1000

    def test_a_key_without_a_spelling_on_the_platform_has_no_names(self) -> None:
        with pytest.raises(ValueError, match="no spelling on macos"):
            exit_names(KeyCombo(frozenset(), "browserback"), "macos")

    def test_a_key_outside_the_vocabulary_has_no_names_on_any_platform(self) -> None:
        for platform in _PLATFORMS:
            with pytest.raises(ValueError, match=f"no spelling on {platform}"):
                exit_names(KeyCombo(frozenset({"ctrl"}), "a; touch x"), platform)
