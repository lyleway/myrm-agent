"""``deny_form``: the spelling a comparison that refuses or asks reads (PTC repair roadmap D8).

Mirrors `core.security.path.containment`. What the comparisons that use it decide is held in
`test_forbidden_zone_spellings` (the forbidden zones of ``check_path_policy``), `test_filesystem` (the dangerous roots)
and `test_engine_canonical_path_forms` (the rules of the permission engine).
"""

from __future__ import annotations

import unicodedata

import pytest

from myrm_agent_harness.core.security.path import containment, deny_form

COMPOSED = "docs/\u00e9.md"
DECOMPOSED = unicodedata.normalize("NFD", COMPOSED)

# Code points whose upper case a single ``NFC(text).casefold()`` pass reads as another name: the form decomposes first.
_FOLDED_ONLY_AFTER_DECOMPOSITION = ["\u0390", "\u03b0", "\u1fd2", "\u1fd3", "\u1fd7", "\u1fe2", "\u1fe3", "\u1fe7"]


@pytest.fixture
def volume_ignoring_case(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(containment, "_FOLDS_CASE", True)


@pytest.mark.usefixtures("volume_ignoring_case")
class TestOnAVolumeThatIgnoresCase:
    @pytest.mark.parametrize(
        "spelling",
        [COMPOSED, COMPOSED.upper(), DECOMPOSED, DECOMPOSED.upper()],
        ids=["composed", "upper", "decomposed", "upper-decomposed"],
    )
    def test_every_spelling_of_a_file_meets_in_one_form(self, spelling: str) -> None:
        assert deny_form(spelling) == deny_form(COMPOSED) == COMPOSED

    def test_a_character_class_keeps_the_one_character_it_names(self) -> None:
        assert deny_form("docs/[\u00c9].md") == "docs/[\u00e9].md"
        assert deny_form("docs/[E\u0301].md") == "docs/[\u00e9].md"

    def test_text_that_is_neither_a_letter_nor_an_accent_is_left_alone(self) -> None:
        assert deny_form("/tmp/a b_1-2.txt/..") == "/tmp/a b_1-2.txt/.."

    def test_every_code_point_of_the_basic_plane_meets_its_other_spellings(self) -> None:
        for code in range(0x10000):
            # A surrogate is no text, and the dotless i has no capital of its own: its upper case folds to another letter.
            if 0xD800 <= code <= 0xDFFF or code == 0x131:
                continue
            char = chr(code)
            form = deny_form(char)
            assert deny_form(form) == form, hex(code)
            assert deny_form(unicodedata.normalize("NFD", char)) == form, hex(code)
            assert deny_form(char.upper()) == form, hex(code)

    @pytest.mark.parametrize("char", _FOLDED_ONLY_AFTER_DECOMPOSITION)
    def test_the_capitals_a_single_composed_pass_misses_are_read_as_the_same_name(self, char: str) -> None:
        assert deny_form(char.upper()) == deny_form(char)


class TestOnAVolumeThatTellsCaseApart:
    def test_the_text_comes_back_as_it_is(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(containment, "_FOLDS_CASE", False)
        texts = [COMPOSED, COMPOSED.upper(), DECOMPOSED, "/Users/Me/.SSH"]

        assert [deny_form(text) for text in texts] == texts
