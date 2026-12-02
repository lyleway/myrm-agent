"""Tests for the helper strategies behind tool-argument recovery."""

import pytest


class TestRecoveryPipelineBranches:
    """Cover additional recovery strategies and helper functions."""

    def test_resolve_parameters_schema_direct(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _resolve_parameters_schema,
        )

        schema = {"parameters": {"type": "object", "properties": {"a": {"type": "string"}}}}
        result = _resolve_parameters_schema(schema)
        assert result is not None
        assert "properties" in result

    def test_resolve_parameters_schema_none(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _resolve_parameters_schema,
        )

        assert _resolve_parameters_schema(None) is None
        assert _resolve_parameters_schema({"parameters": "bad"}) is None

    def test_regex_fallback_extract_with_schema(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _regex_fallback_extract,
        )

        schema = {
            "function": {
                "name": "tool",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "count": {"type": "integer"},
                    },
                },
            }
        }
        text = 'some garbage "path": "/foo/bar" more "count": 42 end'
        result = _regex_fallback_extract(text, schema)
        assert result["path"] == "/foo/bar"
        assert result["count"] == 42

    def test_regex_fallback_extract_boolean_null(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _regex_fallback_extract,
        )

        schema = {
            "function": {
                "name": "tool",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "flag": {"type": "boolean"},
                        "val": {"type": "string"},
                    },
                },
            }
        }
        text = 'err "flag": true "val": null done'
        result = _regex_fallback_extract(text, schema)
        assert result["flag"] is True
        assert result["val"] is None

    def test_regex_fallback_extract_float(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _regex_fallback_extract,
        )

        schema = {
            "function": {
                "name": "tool",
                "parameters": {
                    "type": "object",
                    "properties": {"score": {"type": "number"}},
                },
            }
        }
        text = '"score": 3.14'
        result = _regex_fallback_extract(text, schema)
        assert result["score"] == pytest.approx(3.14)

    def test_regex_fallback_without_schema(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _regex_fallback_extract,
        )

        text = '"command": "ls -la" "path": "/tmp"'
        result = _regex_fallback_extract(text, None)
        assert result["command"] == "ls -la"
        assert result["path"] == "/tmp"

    def test_regex_fallback_embedded_quotes(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _regex_fallback_extract,
        )

        schema = {
            "function": {
                "name": "tool",
                "parameters": {
                    "type": "object",
                    "properties": {"content": {"type": "string"}},
                },
            }
        }
        text = '"content": "print(hello) world"'
        result = _regex_fallback_extract(text, schema)
        assert "hello" in result.get("content", "")

    def test_is_safe_degraded_empty(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _is_safe_degraded_result,
        )

        assert _is_safe_degraded_result({}, None) is False

    def test_is_safe_degraded_with_required(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _is_safe_degraded_result,
        )

        schema = {
            "function": {
                "name": "tool",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            }
        }
        assert _is_safe_degraded_result({"path": "/foo"}, schema) is True
        assert _is_safe_degraded_result({"other": "val"}, schema) is False

    def test_is_safe_degraded_no_schema(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            _is_safe_degraded_result,
        )

        assert _is_safe_degraded_result({"key": "val"}, None) is True
        assert _is_safe_degraded_result({"command": "rm -rf"}, None) is False

    def test_extract_json_from_malformed_response(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            extract_json_from_malformed_response,
        )

        raw = '{"path": "demo.py", "content": "hello"}extra_junk]'
        result = extract_json_from_malformed_response(raw)
        assert result == {"path": "demo.py", "content": "hello"}

    def test_pipeline_failed_recovery(self) -> None:
        from myrm_agent_harness.toolkits.llms.utils.tool_argument_recovery import (
            parse_tool_call_arguments_with_recovery,
        )

        result = parse_tool_call_arguments_with_recovery(
            "completely unparseable garbage !@#$%",
            "unknown_tool",
        )
        assert result.strategy == "failed"
        assert result.degraded is True
