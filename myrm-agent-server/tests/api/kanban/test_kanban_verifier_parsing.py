"""KanbanCompletionVerifier's text handling: the judge's JSON is parsed, the done criteria are normalized, and a long
result is trimmed before the judge reads it."""

from __future__ import annotations

import pytest

from app.core.kanban.verifier import _trim_result_for_judge
from app.core.utils.chat_utils import parse_judge_json


class TestParseJudgeJson:
    def test_valid_json_directly(self) -> None:
        result = parse_judge_json('{"done": true, "reason": "all good"}')
        assert result is not None
        assert result["done"] is True
        assert result["reason"] == "all good"

    def test_json_in_code_block(self) -> None:
        raw = '```json\n{"done": false, "reason": "missing step"}\n```'
        result = parse_judge_json(raw)
        assert result is not None
        assert result["done"] is False

    def test_json_in_bare_code_block(self) -> None:
        raw = '```\n{"done": true, "reason": "ok"}\n```'
        result = parse_judge_json(raw)
        assert result is not None
        assert result["done"] is True

    def test_inline_json_extraction(self) -> None:
        raw = 'Analysis: {"done": false, "reason": "incomplete"} extra text'
        result = parse_judge_json(raw)
        assert result is not None
        assert result["done"] is False
        assert result["reason"] == "incomplete"

    def test_no_json_returns_none(self) -> None:
        assert parse_judge_json("no json here") is None

    def test_json_without_done_key_returns_none(self) -> None:
        assert parse_judge_json('{"result": true}') is None

    def test_unquoted_keys_repaired(self) -> None:
        """json_repair tier salvages single-quoted keys when the optional dep is installed."""
        from myrm_agent_harness.utils import json_parsing as jp

        if jp._json_repair_loads is None:
            pytest.skip("json_repair not installed in test environment")
        result = parse_judge_json("{'done': true, 'reason': 'ok'}")
        assert result is not None
        assert result["done"] is True
        assert result["reason"] == "ok"

    def test_hopeless_garbage_returns_none(self) -> None:
        assert parse_judge_json("{done: ") is None

    def test_unescaped_newline_in_reasoning(self) -> None:
        raw = '{"done": true, "reason": "verified\\nby inspection"}'
        result = parse_judge_json(raw)
        assert result is not None
        assert result["done"] is True


class TestNormalizeDone:
    def test_bool_passthrough(self) -> None:
        obj = '{"done": true, "reason": "x"}'
        assert parse_judge_json(obj)["done"] is True

    def test_string_true_variations(self) -> None:
        for val in ("true", "True", "TRUE", "yes", "Yes", "1"):
            raw = f'{{"done": "{val}", "reason": "r"}}'
            assert parse_judge_json(raw)["done"] is True, f"Failed for {val!r}"

    def test_string_false_variations(self) -> None:
        for val in ("false", "no", "0", "nope"):
            raw = f'{{"done": "{val}", "reason": "r"}}'
            assert parse_judge_json(raw)["done"] is False, f"Failed for {val!r}"


class TestTrimResultForJudge:
    def test_short_result_passthrough(self) -> None:
        assert _trim_result_for_judge("short") == "short"
        assert _trim_result_for_judge("x" * 3000) == "x" * 3000

    def test_long_result_keeps_head_and_tail(self) -> None:
        long = "A" * 2200 + "B" * 1200
        trimmed = _trim_result_for_judge(long)
        assert trimmed.startswith("A" * 2000)
        assert trimmed.endswith("B" * 1000)
        assert "[truncated" in trimmed

    def test_long_result_marks_omitted_count(self) -> None:
        long = "x" * 4000
        trimmed = _trim_result_for_judge(long)
        assert "[truncated 1000 chars]" in trimmed

    def test_empty_result(self) -> None:
        assert _trim_result_for_judge("") == ""
