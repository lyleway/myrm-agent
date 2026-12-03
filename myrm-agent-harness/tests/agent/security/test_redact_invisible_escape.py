"""Tests that the invisible-character escape covers the whole Unicode format category, and every string value of a dict."""

from __future__ import annotations

import json
import sys
import unicodedata

import pytest

from myrm_agent_harness.agent.security.redact import escape_invisible_unicode
from myrm_agent_harness.core.security.redact import escape_invisible_values
from myrm_agent_harness.core.security.redact.nested import CIRCULAR, MAX_DEPTH, TOO_DEEP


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


class TestEscapeInvisibleValues:
    def test_a_string_value_is_escaped_at_any_depth_and_a_key_is_left_alone(self) -> None:
        shown = escape_invisible_values({"a\u202eb": ["x\u200by", {"n": ("p\u034fq",)}], "count": 3})

        assert shown == {"a\u202eb": ["x\\u{200B}y", {"n": ("p\\u{034F}q",)}], "count": 3}

    def test_the_input_is_not_modified(self) -> None:
        payload: dict[str, object] = {"reason": "a\u200bb"}

        escape_invisible_values(payload)

        assert payload == {"reason": "a\u200bb"}

    def test_a_dict_that_holds_itself_comes_back_escaped_and_cut_where_the_loop_closes(self) -> None:
        payload: dict[str, object] = {"reason": "a\u200bb"}
        payload["loop"] = payload

        assert escape_invisible_values(payload) == {"reason": "a\\u{200B}b", "loop": CIRCULAR}

    def test_a_dict_nested_past_the_depth_limit_comes_back_with_the_deep_part_cut(self) -> None:
        deep: dict[str, object] = {"reason": "x\u200by"}
        for _ in range(MAX_DEPTH + 5):
            deep = {"a": deep}

        shown = json.dumps(escape_invisible_values(deep), ensure_ascii=False)

        assert TOO_DEEP in shown
        assert "\u200b" not in shown
