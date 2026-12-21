"""Tests for loop_guard.suggestions — suggestion generation and error analysis."""

from __future__ import annotations

import pytest

from myrm_agent_harness.agent.security.guards.loop_guard import (
    CallRecord,
    ErrorPattern,
    LoopAction,
    LoopGuard,
    SuccessLevel,
    SuggestionPriority,
    WarningLevel,
)
from myrm_agent_harness.agent.security.guards.loop_guard.suggestions import generate_dynamic_suggestion
from myrm_agent_harness.agent.security.guards.loop_guard.suggestions.core import (
    DEFAULT_SUGGESTION,
    analyze_error_pattern,
    analyze_warning_level,
    evaluate_success_level,
    get_severity_level,
    get_tool_suggestion,
    is_result_successful,
    prioritize_suggestions,
)
from myrm_agent_harness.toolkits.web_search.core.error_handling import ACCOUNT_STATE_SENTENCE


class TestGetSeverityLevel:
    def test_warning(self) -> None:
        label, _emoji = get_severity_level(3)
        assert label == "WARNING"

    def test_error(self) -> None:
        label, _ = get_severity_level(7)
        assert label == "ERROR"

    def test_critical(self) -> None:
        label, _ = get_severity_level(10)
        assert label == "CRITICAL"


class TestAnalyzeErrorPattern:
    def test_empty(self) -> None:
        assert analyze_error_pattern("") == ErrorPattern.EMPTY_RESULT

    def test_empty_json(self) -> None:
        assert analyze_error_pattern("[]") == ErrorPattern.EMPTY_RESULT
        assert analyze_error_pattern("{}") == ErrorPattern.EMPTY_RESULT

    def test_file_not_found(self) -> None:
        assert analyze_error_pattern("Error: file not found") == ErrorPattern.FILE_NOT_FOUND

    def test_permission_denied(self) -> None:
        assert analyze_error_pattern("Permission denied: /etc/shadow") == ErrorPattern.PERMISSION_DENIED

    def test_timeout(self) -> None:
        assert analyze_error_pattern("Request timed out") == ErrorPattern.TIMEOUT

    def test_network_error(self) -> None:
        assert analyze_error_pattern("Connection refused") == ErrorPattern.NETWORK_ERROR

    def test_invalid_format(self) -> None:
        assert analyze_error_pattern("Invalid JSON syntax error") == ErrorPattern.INVALID_FORMAT

    def test_error_prefix(self) -> None:
        assert analyze_error_pattern("Error: something went wrong") == ErrorPattern.INVALID_FORMAT

    def test_normal_content(self) -> None:
        assert analyze_error_pattern("Hello world, this is fine") == ErrorPattern.UNKNOWN


class TestAccountStateSentence:
    """A search account that cannot serve requests is worded so the guard never takes it for sandbox probing."""

    # The model rewords the query after each failure but keeps its opening: the text echoes the first 20 characters.
    _QUERIES = (
        "current weather in Paris today",
        "current weather in Paris right now",
        "current weather in Paris tonight",
    )

    @staticmethod
    def _default_path_text(sentence: str, query: str) -> str:
        return f"ToolExecutionError: Web search failed: {sentence} | failed: {query[:20]}... (total: 1)"

    def test_the_sentence_is_not_a_permission_denial(self) -> None:
        text = self._default_path_text(ACCOUNT_STATE_SENTENCE, self._QUERIES[0])

        assert analyze_error_pattern(text) is not ErrorPattern.PERMISSION_DENIED

    def test_the_access_denied_wording_it_replaced_is(self) -> None:
        text = self._default_path_text("Search service access denied (403 Forbidden)", self._QUERIES[0])

        assert analyze_error_pattern(text) is ErrorPattern.PERMISSION_DENIED

    @pytest.mark.parametrize(
        ("sentence", "sandbox_boundary"),
        [
            pytest.param(ACCOUNT_STATE_SENTENCE, False, id="account_state_sentence"),
            pytest.param("Search service access denied (403 Forbidden)", True, id="access_denied_wording"),
        ],
    )
    def test_the_third_identical_failure_with_reworded_queries(self, sentence: str, sandbox_boundary: bool) -> None:
        guard = LoopGuard()
        verdict = None
        for number, query in enumerate(self._QUERIES, 1):
            args: dict[str, object] = {"query": query}
            guard.pre_check("web_search", args, round_id=f"r{number}")
            verdict = guard.record_result("web_search", args, self._default_path_text(sentence, query), errored=True)

        assert verdict is not None
        assert (verdict.action is LoopAction.BREAK) is sandbox_boundary
        assert (verdict.loop_kind == "sandbox_boundary") is sandbox_boundary
        assert guard.sandbox_boundary_triggered is sandbox_boundary


class TestIsResultSuccessful:
    def test_empty_is_failure(self) -> None:
        assert is_result_successful("") is False

    def test_error_is_failure(self) -> None:
        assert is_result_successful("file not found") is False

    def test_normal_is_success(self) -> None:
        assert is_result_successful("Hello world, all good") is True


class TestAnalyzeWarningLevel:
    def test_no_warning(self) -> None:
        assert analyze_warning_level("All good") == WarningLevel.NO_WARN

    def test_empty(self) -> None:
        assert analyze_warning_level("") == WarningLevel.NO_WARN

    def test_critical_warning(self) -> None:
        assert analyze_warning_level("Warning: critical error detected") == WarningLevel.CRITICAL_WARN

    def test_info_warning(self) -> None:
        assert analyze_warning_level("Warning: this is fine, just a note") == WarningLevel.INFO_WARN

    def test_deprecated_warning(self) -> None:
        assert analyze_warning_level("Warning: deprecated API") == WarningLevel.NORMAL_WARN

    def test_generic_warning(self) -> None:
        assert analyze_warning_level("Warning: something happened") == WarningLevel.NORMAL_WARN


class TestEvaluateSuccessLevel:
    def test_empty_is_failure(self) -> None:
        assert evaluate_success_level("tool", "") == SuccessLevel.FAILURE

    def test_error_is_failure(self) -> None:
        assert evaluate_success_level("tool", "file not found") == SuccessLevel.FAILURE

    def test_normal_is_success(self) -> None:
        assert evaluate_success_level("tool", "Hello world") == SuccessLevel.FULL_SUCCESS

    def test_search_empty_is_empty_ok(self) -> None:
        assert evaluate_success_level("web_search_tool", "[]") == SuccessLevel.EMPTY_OK

    def test_memory_empty_is_empty_ok(self) -> None:
        assert evaluate_success_level("memory_search_tool", "[]") == SuccessLevel.EMPTY_OK

    def test_browser_404_is_failure(self) -> None:
        assert evaluate_success_level("browser_navigate_tool", "Page 404 not found") == SuccessLevel.FAILURE

    def test_write_partial_is_partial(self) -> None:
        assert evaluate_success_level("file_write_tool", "partial write completed") == SuccessLevel.PARTIAL_SUCCESS

    def test_execute_exit0_stderr(self) -> None:
        result = evaluate_success_level("bash_code_execute_tool", "exit_code: 0\nstderr: warning")
        assert result == SuccessLevel.PARTIAL_SUCCESS

    def test_critical_warning_is_failure(self) -> None:
        assert evaluate_success_level("tool", "Warning: critical error in process") == SuccessLevel.FAILURE

    def test_deprecated_warning_is_partial(self) -> None:
        assert evaluate_success_level("tool", "Warning: deprecated function used") == SuccessLevel.PARTIAL_SUCCESS

    def test_trivial_test_no_tests_ran(self) -> None:
        assert evaluate_success_level("bash_code_execute_tool", "no tests ran") == SuccessLevel.EMPTY_OK

    def test_trivial_test_collected_0_items(self) -> None:
        assert evaluate_success_level("bash_code_execute_tool", "collected 0 items") == SuccessLevel.EMPTY_OK

    def test_trivial_test_0_passed(self) -> None:
        assert evaluate_success_level("bash_code_execute_tool", "0 passed, 25 skipped") == SuccessLevel.EMPTY_OK

    def test_real_pass_not_trivial(self) -> None:
        assert evaluate_success_level("bash_code_execute_tool", "5 passed in 1.2s") == SuccessLevel.FULL_SUCCESS

    def test_mixed_pass_skip_not_trivial(self) -> None:
        assert evaluate_success_level("bash_code_execute_tool", "10 passed, 5 skipped") == SuccessLevel.FULL_SUCCESS

    def test_non_execute_tool_not_affected(self) -> None:
        assert evaluate_success_level("file_read_tool", "no tests ran") == SuccessLevel.FULL_SUCCESS


def _bash_result(output: str, *, exit_code: int = 0) -> str:
    """Shape of a finished bash result: output block, plus an exit trailer only for a non-zero exit."""
    body = output if exit_code == 0 else f"{output}\n[exit_code: {exit_code}]"
    return f'{{"content": "<<<TOOL_OUTPUT id=\\"a1\\">>>\\n{body}\\n<<<END_TOOL_OUTPUT id=\\"a1\\">>>"}}'


class TestEvaluateSuccessLevelExecutorVerdict:
    """Failure follows the executor's verdict; error words inside returned data do not count."""

    def test_errored_result_is_failure_whatever_it_says(self) -> None:
        assert evaluate_success_level("file_read_tool", "all good", errored=True) == SuccessLevel.FAILURE

    def test_docs_mentioning_errors_deep_inside_are_not_failures(self) -> None:
        doc = "## fetch_pods\nLists pods.\n\n" + "Raises TimeoutError, ConnectionRefused and PermissionDenied.\n" * 5
        for tool in ("skill_select_tool", "file_read_tool", "grep_tool"):
            assert evaluate_success_level(tool, doc) == SuccessLevel.FULL_SUCCESS

    def test_tool_error_text_on_the_first_line_is_still_a_failure(self) -> None:
        text = "Error: file not found: /workspace/a.py\n\nTried: /workspace/a.py"
        assert evaluate_success_level("file_read_tool", text) == SuccessLevel.FAILURE

    def test_bash_exit_zero_with_error_words_in_data_is_not_a_failure(self) -> None:
        out = "pod api-0 CrashLoopBackOff: connection refused (timeout 30s)\\nPermission denied on audit.log"
        assert evaluate_success_level("bash_code_execute_tool", _bash_result(out)) == SuccessLevel.FULL_SUCCESS

    def test_bash_exit_zero_still_reports_trivial_test_runs(self) -> None:
        result = _bash_result("collected 0 items")
        assert evaluate_success_level("bash_code_execute_tool", result) == SuccessLevel.EMPTY_OK

    def test_bash_exit_zero_survives_a_corrupted_json_wrapper(self) -> None:
        """Secret redaction can leave the wrapper unparseable; the output markers still tell the exit."""
        result = _bash_result("token=abc connection refused").replace('"}', "\\ [REDACTED:high_entropy_token]")
        assert evaluate_success_level("bash_code_execute_tool", result) == SuccessLevel.FULL_SUCCESS

    def test_bash_nonzero_exit_is_read_whole(self) -> None:
        result = _bash_result("starting\\nTraceback (most recent call last):\\nValueError: bad input", exit_code=1)
        assert evaluate_success_level("bash_code_execute_tool", result) == SuccessLevel.FAILURE

    def test_bash_result_without_output_block_is_read_whole(self) -> None:
        """A command still running or cut short shows no closed block, so its error wording counts."""
        assert evaluate_success_level("bash_code_execute_tool", "connection refused by host") == SuccessLevel.FAILURE

    def test_browser_error_deep_in_the_page_is_still_a_failure(self) -> None:
        page = "Loading...\n" * 5 + "Page 404 not found"
        assert evaluate_success_level("browser_navigate_tool", page) == SuccessLevel.FAILURE


class TestEvaluateSuccessLevelJsonFieldNames:
    """A JSON object is read for what its values say, not for what its fields are called."""

    def test_a_receipt_whose_field_names_read_like_failures_is_a_success(self) -> None:
        receipt = '{"success": true, "status": "running", "budget": {"timeout_seconds": 600}, "agent_type": "explore"}'
        assert evaluate_success_level("delegate_task_tool", receipt) == SuccessLevel.FULL_SUCCESS

    @pytest.mark.parametrize("name", ["timeout", "connection", "network_status", "invalid"])
    def test_a_field_name_is_no_wording_of_a_failure(self, name: str) -> None:
        answer = f'{{"status": "ok", "{name}": 1}}'
        assert evaluate_success_level("delegate_task_tool", answer) == SuccessLevel.FULL_SUCCESS

    @pytest.mark.parametrize(
        "text",
        [
            '{"status": "running", "note": "Request timed out while polling"}',
            '{"level": "error", "msg": "connection refused"}',
            '{"note": "he said \\"timeout\\": soon", "status": "running"}',
        ],
        ids=["timeout_value", "connection_value", "quoted_name_inside_a_value"],
    )
    def test_a_value_that_reads_like_a_failure_still_is_one(self, text: str) -> None:
        assert evaluate_success_level("delegate_task_tool", text) == SuccessLevel.FAILURE

    @pytest.mark.parametrize(
        "text",
        [
            'Request failed: "timeout": 30s exceeded',
            'config entry "invalid": rejected',
            'The step failed: "permission denied": see logs',
        ],
        ids=["timeout", "invalid", "permission_denied"],
    )
    def test_a_quoted_word_outside_an_object_is_part_of_the_sentence(self, text: str) -> None:
        assert evaluate_success_level("delegate_task_tool", text) == SuccessLevel.FAILURE


class TestPrioritizeSuggestions:
    def test_empty(self) -> None:
        assert prioritize_suggestions([]) == DEFAULT_SUGGESTION

    def test_single(self) -> None:
        result = prioritize_suggestions([(SuggestionPriority.HIGH, "do this")])
        assert "do this" in result

    def test_sorted_by_priority(self) -> None:
        result = prioritize_suggestions(
            [
                (SuggestionPriority.LOW, "low"),
                (SuggestionPriority.HIGH, "high"),
                (SuggestionPriority.MEDIUM, "medium"),
            ]
        )
        parts = result.split(" | ")
        assert "high" in parts[0]

    def test_quality_scores_filter(self) -> None:
        result = prioritize_suggestions(
            [(SuggestionPriority.HIGH, "bad"), (SuggestionPriority.MEDIUM, "good")],
            quality_scores={"bad": -0.5, "good": 0.8},
        )
        assert "bad" not in result
        assert "good" in result

    def test_quality_scores_promote(self) -> None:
        result = prioritize_suggestions([(SuggestionPriority.MEDIUM, "promoted")], quality_scores={"promoted": 0.8})
        assert "promoted" in result


class TestGetToolSuggestion:
    def test_known_tool(self) -> None:
        s = get_tool_suggestion("memory_search_tool")
        assert "categories" in s or "profile_key" in s

    def test_browser_navigate_suggests_web_fetch_for_read_only(self) -> None:
        s = get_tool_suggestion("browser_navigate_tool")
        assert "web_fetch_tool" in s

    def test_web_fetch_suggests_browser_for_js_pages(self) -> None:
        s = get_tool_suggestion("web_fetch_tool")
        assert "browser_navigate_tool" in s

    def test_unknown_tool(self) -> None:
        assert get_tool_suggestion("unknown_tool_xyz") == DEFAULT_SUGGESTION


class TestGenerateDynamicSuggestion:
    def test_no_relevant_calls(self) -> None:
        result = generate_dynamic_suggestion("memory_search_tool", [])
        assert result == get_tool_suggestion("memory_search_tool")

    def test_with_relevant_calls(self) -> None:
        calls = [
            CallRecord(tool_name="memory_search_tool", args_hash="abc", args={"query": "test"}),
        ]
        result = generate_dynamic_suggestion("memory_search_tool", calls)
        assert isinstance(result, str)
        assert len(result) > 0

    def test_unknown_tool_fallback(self) -> None:
        calls = [
            CallRecord(tool_name="custom_tool", args_hash="abc", args={}),
        ]
        result = generate_dynamic_suggestion("custom_tool", calls)
        assert result == DEFAULT_SUGGESTION
