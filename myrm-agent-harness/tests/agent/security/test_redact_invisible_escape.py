"""Tests that ``escape_invisible_unicode`` escapes the whole Unicode format category, not a fixed list."""

from __future__ import annotations

import sys
import unicodedata

import pytest

from myrm_agent_harness.agent.security.redact import escape_invisible_unicode


class TestEscapeInvisibleUnicodeFormatCategory:
    @pytest.mark.parametrize(
        ("codepoint", "escape"),
        [
            pytest.param(0x202E, "\\u{202E}", id="right-to-left-override"),
            pytest.param(0x202A, "\\u{202A}", id="left-to-right-embedding"),
            pytest.param(0x2066, "\\u{2066}", id="left-to-right-isolate"),
            pytest.param(0x2069, "\\u{2069}", id="pop-directional-isolate"),
            pytest.param(0x200E, "\\u{200E}", id="left-to-right-mark"),
            pytest.param(0x200F, "\\u{200F}", id="right-to-left-mark"),
            pytest.param(0xE0041, "\\u{E0041}", id="tag-character"),
        ],
    )
    def test_bidirectional_and_tag_characters_are_escaped(self, codepoint: int, escape: str) -> None:
        assert escape_invisible_unicode(f"rm{chr(codepoint)} -rf") == f"rm{escape} -rf"

    def test_every_format_character_is_escaped(self) -> None:
        format_chars = [chr(cp) for cp in range(sys.maxunicode + 1) if unicodedata.category(chr(cp)) == "Cf"]
        assert len(format_chars) > 100

        result = escape_invisible_unicode("".join(format_chars))

        assert not any(char in result for char in format_chars)
        assert result.count("\\u{") == len(format_chars)

    def test_a_non_ascii_text_without_a_hidden_character_is_returned_unchanged(self) -> None:
        text = "把文件移到 café ➜ می خواهم ❤\ufe0f 👍🏽"

        assert escape_invisible_unicode(text) is text
