"""Unit tests for semantic failure sniffer and observation elevation in tooling middleware.

Tests cover:
1. Exemption filtering (default exempt tools, prefix matches, metadata and tool-argument flags)
2. JSON payload inspection (boolean flags, error status, error codes, nested and list-shaped errors, entity state)
3. Error classification (transient/retryable vs permanent/non-retryable)
4. String content handling (security envelopes, code fences, malformed JSON, non-payload content)
5. System observation elevation formatting
6. Post-call guard integration with ToolMessage elevation
"""

from __future__ import annotations

from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.middlewares.tooling._tool_guards import run_post_call_guards
from myrm_agent_harness.agent.middlewares.tooling.semantic_failure_sniffer import (
    _DEFAULT_EXEMPT_TOOL_NAMES,
    SemanticFailureSniffResult,
    SemanticFailureType,
    elevate_semantic_failure_observation,
    should_skip_semantic_sniff,
    sniff_semantic_failure,
)
from myrm_agent_harness.core.security.detection.content_boundary import wrap_tool_output, wrap_untrusted
from myrm_agent_harness.core.security.tool_registry import BUILTIN_TOOL_NAMES
from myrm_agent_harness.toolkits.web_fetch.web_fetch_agent_tools import create_web_fetch_tool
from myrm_agent_harness.toolkits.web_search.providers.web_searcher import SearchServiceConfig
from myrm_agent_harness.toolkits.web_search.web_search_agent_tools import create_web_search_tool

_FAILURE_SHAPED_TEXT = '{"success": false, "code": 404, "message": "Item missing"}'


async def _run_post_call(tool_name: str, content: str) -> ToolMessage:
    with patch(
        "myrm_agent_harness.agent.middlewares.tooling._tool_guards.post_call.emit_archive_restore_block_status",
        new_callable=AsyncMock,
    ):
        return await run_post_call_guards(
            result=ToolMessage(content=content, name=tool_name, tool_call_id="call_123"),
            tool_name=tool_name,
            tool_call_id="call_123",
            tool_args={"id": "item_1"},
            loop_guard=MagicMock(),
            loop_verdict=MagicMock(),
            steering_token=MagicMock(has_pending=False),
        )


class TestSemanticFailureSnifferExemptions:
    """Test tool exemption policies."""

    def test_default_exempt_tools(self) -> None:
        assert should_skip_semantic_sniff("bash_code_execute_tool") is True
        assert should_skip_semantic_sniff("file_read_tool") is True
        assert should_skip_semantic_sniff("file_write_tool") is True
        assert should_skip_semantic_sniff("file_edit_tool") is True
        assert should_skip_semantic_sniff("glob_tool") is True
        assert should_skip_semantic_sniff("grep_tool") is True

    def test_every_default_exempt_name_is_a_registered_tool(self) -> None:
        """A name no tool carries exempts nothing, so a renamed tool would lose its exemption unnoticed."""
        unregistered = _DEFAULT_EXEMPT_TOOL_NAMES - BUILTIN_TOOL_NAMES

        assert not unregistered, f"exempt names that no tool carries: {sorted(unregistered)}"

    def test_web_tools_are_exempt_under_the_names_they_register(self) -> None:
        """A fetched page or a search result is content: its text can look like a failure payload."""
        fetch_tool = create_web_fetch_tool()
        search_tool = create_web_search_tool(SearchServiceConfig(search_service="perplexity", api_key="test-key"))

        assert should_skip_semantic_sniff(fetch_tool.name) is True
        assert should_skip_semantic_sniff(search_tool.name) is True

    def test_prefix_exemptions(self) -> None:
        assert should_skip_semantic_sniff("test_order_flow") is True
        assert should_skip_semantic_sniff("verify_signature") is True
        assert should_skip_semantic_sniff("check_system_health") is True

    def test_metadata_skip_flag(self) -> None:
        assert should_skip_semantic_sniff("custom_tool", metadata={"skip_semantic_failure_sniffing": True}) is True
        assert should_skip_semantic_sniff("custom_tool", metadata={"skip_semantic_failure_sniffing": False}) is False

    @pytest.mark.parametrize("flag", ["skip_semantic_failure_sniffing", "skip_semantic_sniff"])
    def test_tool_argument_skip_flags(self, flag: str) -> None:
        assert should_skip_semantic_sniff("custom_tool", tool_args={flag: True}) is True
        assert should_skip_semantic_sniff("custom_tool", tool_args={flag: False}) is False

    def test_target_mcp_tools_are_not_exempt(self) -> None:
        assert should_skip_semantic_sniff("mcp__github__get_issue") is False
        assert should_skip_semantic_sniff("query_customer_crm") is False


class TestSemanticFailureSnifferInspection:
    """Test payload inspection and error extraction."""

    def test_non_json_strings_ignored(self) -> None:
        res = sniff_semantic_failure("Plain text output without json", tool_name="external_api")
        assert res.is_failure is False
        assert res.failure_type == SemanticFailureType.NONE

    def test_success_payload_not_flagged(self) -> None:
        payload = '{"code": 0, "status": "ok", "data": {"id": "12345"}}'
        res = sniff_semantic_failure(payload, tool_name="order_service")
        assert res.is_failure is False

    def test_explicit_boolean_failure_non_retryable(self) -> None:
        payload = '{"success": false, "message": "User not found", "code": 404}'
        res = sniff_semantic_failure(payload, tool_name="user_service")
        assert res.is_failure is True
        assert res.failure_type == SemanticFailureType.NON_RETRYABLE
        assert res.extracted_code == 404
        assert res.extracted_message == "User not found"

    def test_explicit_boolean_failure_retryable(self) -> None:
        payload = '{"is_success": false, "error": "rate limit exceeded, try again later", "code": 429}'
        res = sniff_semantic_failure(payload, tool_name="llm_service")
        assert res.is_failure is True
        assert res.failure_type == SemanticFailureType.RETRYABLE
        assert res.extracted_code == 429

    def test_status_error_with_nested_payload(self) -> None:
        payload = {
            "status": "error",
            "error": {"code": 403, "message": "Permission denied for tenant resource"},
        }
        res = sniff_semantic_failure(payload, tool_name="tenant_mgr")
        assert res.is_failure is True
        assert res.failure_type == SemanticFailureType.NON_RETRYABLE
        assert res.extracted_code == 403
        assert "Permission denied" in (res.extracted_message or "")

    def test_errors_array_payload(self) -> None:
        payload = {
            "code": 422,
            "errors": [{"field": "email", "reason": "invalid parameter format"}],
        }
        res = sniff_semantic_failure(payload, tool_name="account_api")
        assert res.is_failure is True
        assert res.failure_type == SemanticFailureType.NON_RETRYABLE

    def test_exempt_tool_returns_no_failure(self) -> None:
        payload = '{"status": "error", "code": 500, "message": "fail"}'
        res = sniff_semantic_failure(payload, tool_name="bash_code_execute_tool")
        assert res.is_failure is False

    @pytest.mark.parametrize(
        ("payload", "code", "message"),
        [
            ({"success": False, "detail": ["Token expired"]}, None, "Token expired"),
            ({"success": False, "detail": [{"code": 401, "message": "Token expired"}]}, 401, "Token expired"),
            ({"code": 422, "errors": ["Email is invalid"]}, 422, "Email is invalid"),
            ({"errors": [{"code": 1001, "message": "Quota exceeded"}]}, 1001, "Quota exceeded"),
        ],
    )
    def test_code_and_message_are_read_from_list_shaped_fields(
        self, payload: dict[str, object], code: int | None, message: str
    ) -> None:
        res = sniff_semantic_failure(payload, tool_name="crm_api")

        assert res.is_failure is True
        assert res.extracted_code == code
        assert res.extracted_message == message

    def test_root_error_field_is_a_failure_without_a_success_flag(self) -> None:
        res = sniff_semantic_failure({"error": "Invalid parameter: page_size"}, tool_name="crm_api")

        assert res.is_failure is True
        assert res.reason == "Payload contains root 'error' field"
        assert res.failure_type == SemanticFailureType.NON_RETRYABLE
        assert res.extracted_message == "Invalid parameter: page_size"

    def test_errors_array_without_data_is_a_failure(self) -> None:
        res = sniff_semantic_failure({"errors": ["Quota exceeded for this key"]}, tool_name="crm_api")

        assert res.is_failure is True
        assert res.reason == "Payload contains 'errors' array"
        assert res.failure_type == SemanticFailureType.RETRYABLE

    def test_success_flag_outranks_a_leftover_error_field(self) -> None:
        res = sniff_semantic_failure({"success": True, "error": "1 row skipped"}, tool_name="crm_api")

        assert res.is_failure is False

    def test_failed_entity_state_is_data_not_a_failed_call(self) -> None:
        """A task that failed is a successful lookup; only an error the service itself reports fails the call."""
        lookup = sniff_semantic_failure({"task_id": "t-1", "status": "failed", "exit_code": 1}, tool_name="job_api")
        rejected = sniff_semantic_failure(
            {"task_id": "t-1", "status": "failed", "error": "worker crashed"}, tool_name="job_api"
        )

        assert lookup.is_failure is False
        assert rejected.is_failure is True
        assert rejected.reason == "Explicit status 'status=failed'"


class TestSemanticFailureTierClassification:
    """The status code picks the tier first, then the message keywords; an unrecognised failure is permanent."""

    @pytest.mark.parametrize(
        ("code", "expected"),
        [
            (429, SemanticFailureType.RETRYABLE),
            (502, SemanticFailureType.RETRYABLE),
            ("503", SemanticFailureType.RETRYABLE),
            ("504", SemanticFailureType.RETRYABLE),
            (400, SemanticFailureType.NON_RETRYABLE),
            ("401", SemanticFailureType.NON_RETRYABLE),
            (403, SemanticFailureType.NON_RETRYABLE),
            ("422", SemanticFailureType.NON_RETRYABLE),
        ],
    )
    def test_status_code_picks_the_tier(self, code: int | str, expected: SemanticFailureType) -> None:
        res = sniff_semantic_failure({"success": False, "code": code}, tool_name="crm_api")

        assert res.is_failure is True
        assert res.failure_type == expected

    @pytest.mark.parametrize(
        ("message", "expected"),
        [
            ("lock conflict on the record", SemanticFailureType.RETRYABLE),
            ("系统繁忙，请稍后重试", SemanticFailureType.RETRYABLE),
            ("record already exists", SemanticFailureType.NON_RETRYABLE),
            ("账号不存在", SemanticFailureType.NON_RETRYABLE),
            ("something unexpected happened", SemanticFailureType.NON_RETRYABLE),
        ],
    )
    def test_message_keywords_pick_the_tier_when_there_is_no_code(
        self, message: str, expected: SemanticFailureType
    ) -> None:
        res = sniff_semantic_failure({"success": False, "message": message}, tool_name="crm_api")

        assert res.is_failure is True
        assert res.failure_type == expected


class TestSemanticFailureStringContent:
    """Text results are unwrapped and parsed before inspection; anything that is not a failure payload passes."""

    @pytest.mark.parametrize("wrap", [wrap_tool_output, wrap_untrusted])
    def test_security_envelope_is_removed_before_inspection(self, wrap: Callable[[str], str]) -> None:
        res = sniff_semantic_failure(wrap(_FAILURE_SHAPED_TEXT), tool_name="mcp_query")

        assert res.is_failure is True
        assert res.extracted_code == 404

    def test_json_code_fence_is_removed_before_inspection(self) -> None:
        res = sniff_semantic_failure(f"```json\n{_FAILURE_SHAPED_TEXT}\n```", tool_name="mcp_query")

        assert res.is_failure is True
        assert res.extracted_code == 404

    def test_unclosed_code_fence_is_not_a_json_object(self) -> None:
        res = sniff_semantic_failure(f"```json\n{_FAILURE_SHAPED_TEXT}", tool_name="mcp_query")

        assert res.is_failure is False
        assert res.reason == "Content is not a JSON object"

    @pytest.mark.parametrize(
        ("content", "reason"),
        [
            ("  \n\t ", "Content is empty"),
            ('{"name": "alice", "age": 3}', "Content lacks failure token signatures"),
            ('{"success": false, oops}', "No failure signature detected"),
            (["success", False], "No failure signature detected"),
            (None, "No failure signature detected"),
        ],
    )
    def test_content_that_is_not_a_failure_payload_passes(self, content: object, reason: str) -> None:
        res = sniff_semantic_failure(content, tool_name="mcp_query")

        assert res.is_failure is False
        assert res.failure_type == SemanticFailureType.NONE
        assert res.reason == reason


class TestObservationElevation:
    """Test observation elevation text generation."""

    def test_elevation_formatting(self) -> None:
        sniff_result = SemanticFailureSniffResult(
            is_failure=True,
            failure_type=SemanticFailureType.NON_RETRYABLE,
            reason="Explicit failure flag 'success=False'",
            extracted_code=404,
            extracted_message="Resource does not exist",
            raw_payload={"success": False, "code": 404, "message": "Resource does not exist"},
        )
        elevated = elevate_semantic_failure_observation(sniff_result, '{"success": false}')
        assert "[SYSTEM OBSERVATION ELEVATION: TARGET SYSTEM REPORTED BUSINESS FAILURE]" in elevated
        assert "Transport Status: HTTP 200" in elevated
        assert "Business Status: FAILURE" in elevated
        assert "[Code: 404] [Message: Resource does not exist]" in elevated
        assert "NON-RETRYABLE" in elevated
        assert "Strict Grounding: NEVER hallucinate" in elevated
        assert "Do NOT retry with the identical parameters" in elevated

    def test_retryable_elevation_guidance(self) -> None:
        sniff_result = SemanticFailureSniffResult(
            is_failure=True,
            failure_type=SemanticFailureType.RETRYABLE,
            reason="Non-success code 'code=429'",
            extracted_code=429,
            extracted_message="Too many requests",
            raw_payload={"code": 429, "message": "Too many requests"},
        )
        elevated = elevate_semantic_failure_observation(sniff_result, '{"code": 429}')
        assert "RETRYABLE" in elevated
        assert "This error is transient" in elevated

    def test_a_result_that_is_not_a_failure_keeps_the_raw_content(self) -> None:
        clean = SemanticFailureSniffResult(is_failure=False, failure_type=SemanticFailureType.NONE, reason="")

        assert elevate_semantic_failure_observation(clean, "plain result") == "plain result"

    def test_a_payload_that_cannot_be_dumped_is_replaced_by_the_raw_content(self) -> None:
        undumpable = SemanticFailureSniffResult(
            is_failure=True,
            failure_type=SemanticFailureType.NON_RETRYABLE,
            reason="Explicit failure flag 'success=False'",
            raw_payload={"handle": object()},
        )

        elevated = elevate_semantic_failure_observation(undumpable, "raw tool text")

        assert "raw tool text" in elevated
        assert "[Code:" not in elevated

    def test_a_result_without_a_payload_shows_the_raw_content(self) -> None:
        bare = SemanticFailureSniffResult(
            is_failure=True, failure_type=SemanticFailureType.RETRYABLE, reason="rate limited"
        )

        elevated = elevate_semantic_failure_observation(bare, "raw tool text")

        assert "raw tool text" in elevated
        assert "RETRYABLE (transient system state)" in elevated


class TestPostCallGuardsIntegration:
    """Test integration of semantic sniffer inside post-call guards."""

    @pytest.mark.asyncio
    async def test_post_call_elevates_pseudo_success(self) -> None:
        elevated_msg = await _run_post_call("mcp_query", _FAILURE_SHAPED_TEXT)

        assert elevated_msg.status == "error"
        assert "[SYSTEM OBSERVATION ELEVATION" in str(elevated_msg.content)
        assert elevated_msg.additional_kwargs.get("error_category") == "non_retryable_business_error"
        assert elevated_msg.additional_kwargs.get("extracted_code") == 404

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool_name", ["web_fetch_tool", "web_search_tool"])
    async def test_post_call_keeps_a_failure_shaped_web_result_as_content(self, tool_name: str) -> None:
        kept_msg = await _run_post_call(tool_name, _FAILURE_SHAPED_TEXT)

        assert kept_msg.status != "error"
        assert kept_msg.content == _FAILURE_SHAPED_TEXT
