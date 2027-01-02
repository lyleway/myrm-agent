"""Tests for KanbanCompletionVerifier (fail-closed hallucination gate).

Covers: strict single-object JSON verdicts, strict criteria validation, evidence coverage/truncation rejection,
candidate-directory + repo/version binding and shell-result reuse, outcome classification, and the mock LLM flow.
The legacy shared parser contract lives in ``test_kanban_verifier_parsing.py`` and stays unchanged.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from myrm_agent_harness.agent.goals.verification.base import VerificationResult as CriterionResult
from myrm_agent_harness.toolkits.kanban.types import VerificationOutcome

from app.core.kanban.criteria import CriteriaValidationError
from app.core.kanban.verifier import KanbanCompletionVerifier, _parse_criteria
from tests.api.kanban._kanban_verifier_support import (
    INVALID_CRITERIA_VALUES,
    init_git_repo,
)
from tests.api.kanban._kanban_verifier_support import (
    make_task as _make_task,
)
from tests.api.kanban._kanban_verifier_support import (
    mock_platform_llm as _mock_platform_llm,
)


class TestCriteriaParsingStrict:
    def test_list_string_criteria_parsed_as_semantic(self) -> None:
        shell_configs, semantic_texts = _parse_criteria(["step A done", "step B done"])
        assert shell_configs == []
        assert semantic_texts == ["step A done", "step B done"]

    def test_structured_criteria_parsed(self) -> None:
        raw = [
            {"type": "shell", "command": "test -f /output.csv"},
            {"type": "semantic", "criteria": "report is complete"},
        ]
        shell_configs, semantic_texts = _parse_criteria(raw)
        assert shell_configs == [{"type": "shell", "command": "test -f /output.csv"}]
        assert semantic_texts == ["report is complete"]

    def test_plain_string_criteria_parsed(self) -> None:
        assert _parse_criteria("must pass all tests") == ([], ["must pass all tests"])

    def test_none_criteria_is_unconfigured(self) -> None:
        assert _parse_criteria(None) == ([], [])

    @pytest.mark.parametrize("raw", INVALID_CRITERIA_VALUES)
    def test_explicit_empty_and_mixed_bad_items_reject_whole_group(self, raw: object) -> None:
        with pytest.raises(CriteriaValidationError):
            _parse_criteria(raw)


class TestKanbanCompletionVerifier:
    @pytest.mark.asyncio
    async def test_no_criteria_passes_through_as_unconfigured(self) -> None:
        result = await KanbanCompletionVerifier().verify(_make_task(), "done")
        assert result.passed is True
        assert result.outcome == VerificationOutcome.UNCONFIGURED

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad", ["", "  ", [], [{"type": "semantic", "criteria": "ok"}, {"type": "bad"}]])
    async def test_empty_or_mixed_bad_metadata_criteria_fail_closed(self, bad: object) -> None:
        result = await KanbanCompletionVerifier().verify(_make_task(bad), "done")
        assert result.passed is False
        assert result.outcome == VerificationOutcome.JUDGE_UNAVAILABLE
        assert result.retryable is False
        assert "Invalid completion_criteria" in (result.reason or "")

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_shell_criterion_receives_candidate_dir_and_version_context(
        self, mock_shell_cls: MagicMock, tmp_path: Path
    ) -> None:
        repo, head = init_git_repo(tmp_path)
        mock_instance = AsyncMock()
        mock_instance.verify.return_value = CriterionResult(passed=True)
        mock_shell_cls.return_value = mock_instance

        task = _make_task(
            [{"type": "shell", "command": "echo ok", "timeout_seconds": 30}],
            workspace_path=str(repo),
        )
        result = await KanbanCompletionVerifier().verify(task, "done")

        assert result.passed is True
        assert result.outcome == VerificationOutcome.PASSED
        mock_shell_cls.assert_called_once_with(
            command="echo ok",
            timeout_seconds=30,
            candidate_dir=str(repo),
            repo=str(repo.resolve()),
            version="main",
            commit=head,
        )
        assert result.evidence == [
            {
                "condition": "shell: echo ok",
                "passed": True,
                "kind": "shell",
                "repo": str(repo.resolve()),
                "version": "main",
                "commit": head,
                "directory": str(repo),
                "detail": "",
            }
        ]

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_shell_uses_existing_task_worktree_directory(
        self, mock_shell_cls: MagicMock, tmp_path: Path
    ) -> None:
        repo, head = init_git_repo(tmp_path)
        worktree = repo / ".worktrees" / "feature-x-test123"
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        subprocess.run(
            ["git", "worktree", "add", "-q", "-b", "feature/x-test123", str(worktree)],
            cwd=repo,
            check=True,
            env=env,
        )
        mock_instance = AsyncMock()
        mock_instance.verify.return_value = CriterionResult(passed=True)
        mock_shell_cls.return_value = mock_instance

        task = _make_task([{"type": "shell", "command": "echo ok"}], workspace_path=str(repo), branch="feature/x")
        result = await KanbanCompletionVerifier().verify(task, "done")

        assert result.passed is True
        assert mock_shell_cls.call_args.kwargs["candidate_dir"] == str(worktree)
        assert mock_shell_cls.call_args.kwargs["commit"] == head
        assert result.evidence[0]["directory"] == str(worktree)
        assert result.evidence[0]["commit"] == head

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_shell_criteria_failure_skips_llm(self, mock_shell_cls: MagicMock) -> None:
        mock_instance = AsyncMock()
        mock_instance.verify.return_value = CriterionResult(passed=False, reason="file not found", error_logs="exit 1")
        mock_shell_cls.return_value = mock_instance

        task = _make_task(
            [
                {"type": "shell", "command": "test -f /missing.csv"},
                {"type": "semantic", "criteria": "data is complete"},
            ]
        )
        with patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock) as mock_load:
            result = await KanbanCompletionVerifier().verify(task, "done")

        assert result.passed is False
        assert result.outcome == VerificationOutcome.QUALITY_FAILED
        assert "Shell verification failed" in (result.reason or "")
        mock_load.assert_not_called()

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_shell_criteria_failure_produces_structured_comment(self, mock_shell_cls: MagicMock) -> None:
        mock_instance = AsyncMock()
        mock_instance.verify.return_value = CriterionResult(passed=False, reason="file not found", error_logs="exit 1")
        mock_shell_cls.return_value = mock_instance

        task = _make_task([{"type": "shell", "command": "test -f /missing.csv"}])
        result = await KanbanCompletionVerifier().verify(task, "done")
        assert result.passed is False
        assert len(result.comments) == 1
        assert result.comments[0]["severity"] == "critical"
        assert "Command failed: test -f /missing.csv" in str(result.comments[0]["message"])
        assert result.comments[0]["fix_suggestion"]

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_shell_only_criteria_passes(self, mock_shell_cls: MagicMock) -> None:
        mock_instance = AsyncMock()
        mock_instance.verify.return_value = CriterionResult(passed=True)
        mock_shell_cls.return_value = mock_instance
        result = await KanbanCompletionVerifier().verify(
            _make_task([{"type": "shell", "command": "test -f /output.csv"}]), "done"
        )
        assert result.passed is True
        assert result.outcome == VerificationOutcome.PASSED

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_shell_pass_then_semantic(
        self, mock_shell_cls: MagicMock, mock_load_llm: AsyncMock
    ) -> None:
        mock_instance = AsyncMock()
        mock_instance.verify.return_value = CriterionResult(passed=True)
        mock_shell_cls.return_value = mock_instance
        mock_load_llm.return_value = _mock_platform_llm('{"done": true, "reason": "all good"}')
        task = _make_task(
            [
                {"type": "shell", "command": "test -f /output.csv"},
                {"type": "semantic", "criteria": "report is complete"},
            ]
        )
        result = await KanbanCompletionVerifier().verify(task, "done")
        assert result.passed is True
        assert result.outcome == VerificationOutcome.PASSED
        assert len(result.evidence) == 2
        assert {item["kind"] for item in result.evidence} == {"shell", "semantic"}
        mock_load_llm.return_value.ainvoke.assert_awaited_once()

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    async def test_judge_retry_reuses_passed_shell_result(
        self, mock_load_llm: AsyncMock, mock_shell_cls: MagicMock
    ) -> None:
        shell_instance = AsyncMock()
        shell_instance.verify.return_value = CriterionResult(passed=True)
        mock_shell_cls.return_value = shell_instance
        invalid = MagicMock()
        invalid.content = "Example: {\"done\": true}. Final: FAIL"
        valid = MagicMock()
        valid.content = '{"done": true, "reason": "ok"}'
        llm = MagicMock()
        llm.ainvoke = AsyncMock(side_effect=[invalid, valid])
        mock_load_llm.return_value = llm

        verifier = KanbanCompletionVerifier()
        task = _make_task(
            [
                {"type": "shell", "command": "test -f /out.txt"},
                {"type": "semantic", "criteria": "output is valid"},
            ]
        )
        with verifier.verification_cycle():
            first = await verifier.verify(task, "done")
            second = await verifier.verify(task, "done")

        assert first.passed is False
        assert first.outcome == VerificationOutcome.JUDGE_UNAVAILABLE
        assert second.passed is True
        assert second.outcome == VerificationOutcome.PASSED
        assert shell_instance.verify.await_count == 1
        assert llm.ainvoke.await_count == 2
        assert len(second.evidence) == 2

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_shell_cache_does_not_cross_verification_cycles(self, mock_shell_cls: MagicMock) -> None:
        shell_instance = AsyncMock()
        shell_instance.verify.side_effect = [
            CriterionResult(passed=True),
            CriterionResult(passed=False, reason="changed files broke shell check", fault_kind="CODE_DEFECT_FAILURE"),
        ]
        mock_shell_cls.return_value = shell_instance
        verifier = KanbanCompletionVerifier()
        task = _make_task([{"type": "shell", "command": "pytest -q"}])

        with verifier.verification_cycle():
            first = await verifier.verify(task, "done")
        with verifier.verification_cycle():
            second = await verifier.verify(task, "done")

        assert first.passed is True
        assert second.passed is False
        assert second.outcome == VerificationOutcome.QUALITY_FAILED
        assert shell_instance.verify.await_count == 2

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_shell_infra_fault_is_judge_unavailable_not_quality_failed(
        self, mock_shell_cls: MagicMock
    ) -> None:
        shell_instance = AsyncMock()
        shell_instance.verify.return_value = CriterionResult(
            passed=False,
            reason="System Error: Sandbox executor not found. Cannot verify.",
            error_logs="Missing execution environment.",
            fault_kind="INFRA_ENVIRONMENT_FAILURE",
        )
        mock_shell_cls.return_value = shell_instance

        result = await KanbanCompletionVerifier().verify(
            _make_task([{"type": "shell", "command": "pytest"}]), "done"
        )

        assert result.passed is False
        assert result.outcome == VerificationOutcome.JUDGE_UNAVAILABLE
        assert result.retryable is True
        assert "Shell verification unavailable" in (result.reason or "")

    @pytest.mark.asyncio
    @patch("app.core.kanban.verifier.ShellCriterion")
    async def test_missing_workspace_directory_fails_closed(self, mock_shell_cls: MagicMock, tmp_path: Path) -> None:
        missing = tmp_path / "missing"
        result = await KanbanCompletionVerifier().verify(
            _make_task([{"type": "shell", "command": "echo ok"}], workspace_path=str(missing)),
            "done",
        )
        assert result.passed is False
        assert result.outcome == VerificationOutcome.QUALITY_FAILED
        assert "Verification evidence unreadable" in (result.reason or "")
        assert result.evidence[0]["directory"] == str(missing)
        assert result.evidence[0]["passed"] is False
        mock_shell_cls.assert_not_called()

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    async def test_judge_returns_done_true(self, mock_load_llm: AsyncMock) -> None:
        mock_load_llm.return_value = _mock_platform_llm('{"done": true, "reason": "All criteria met"}')
        result = await KanbanCompletionVerifier().verify(_make_task("Must pass tests"), "All tests passed")
        assert result.passed is True
        assert result.outcome == VerificationOutcome.PASSED
        assert "All criteria met" in (result.reason or "")

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    async def test_judge_returns_done_false_is_quality_failed(self, mock_load_llm: AsyncMock) -> None:
        mock_load_llm.return_value = _mock_platform_llm('{"done": false, "reason": "Tests not run"}')
        result = await KanbanCompletionVerifier().verify(_make_task("Run all tests"), "I wrote the code")
        assert result.passed is False
        assert result.outcome == VerificationOutcome.QUALITY_FAILED
        assert result.retryable is False
        assert "Tests not run" in (result.reason or "")

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    @pytest.mark.parametrize(
        "raw",
        [
            '```json\n{"done": true, "reason": "confirmed"}\n```',
            "PASS - looks good to me",
            "PASSAGE INCOMPLETE",
            '{"done": "true", "reason": "string bool"}',
            '{"done": 1, "reason": "number bool"}',
            '{"done": [false], "reason": "list bool"}',
            '{"done": true, "reason": 1}',
            '{"done": true, "reason": "ok", "comments": "oops"}',
            '{"done": true, "reason": "ok", "comments": [{"message": "ok"}, "bad"]}',
            '{"done": true, "reason": "ok", "extra": NaN}',
            '{"done": true, "reason": "ok", "extra": Infinity}',
            '{"done": true, "reason": "ok", "extra": -Infinity}',
            '{"done": true, "reason": "ok", "done": false}',
            '{"done": true, "reason": "ok",}',
            'Example: {"done": true}. Final: FAIL',
            '{"done": true, "reason": "ok"}{"done": false, "reason": "no"}',
            "",
        ],
    )
    async def test_invalid_judge_verdicts_never_pass(self, mock_load_llm: AsyncMock, raw: str) -> None:
        mock_load_llm.return_value = _mock_platform_llm(raw)
        result = await KanbanCompletionVerifier().verify(_make_task("check"), "done")
        assert result.passed is False
        assert result.outcome == VerificationOutcome.JUDGE_UNAVAILABLE
        assert result.retryable is True

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    async def test_llm_exception_is_judge_unavailable(self, mock_load_llm: AsyncMock) -> None:
        failing_llm = MagicMock()
        failing_llm.ainvoke = AsyncMock(side_effect=RuntimeError("API unavailable"))
        mock_load_llm.return_value = failing_llm
        result = await KanbanCompletionVerifier().verify(_make_task("check"), "done")
        assert result.passed is False
        assert result.outcome == VerificationOutcome.JUDGE_UNAVAILABLE
        assert result.error_logs is not None
        assert "API unavailable" in result.error_logs

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    async def test_long_result_is_rejected_without_blind_judge_call(self, mock_load_llm: AsyncMock) -> None:
        mock_load_llm.return_value = _mock_platform_llm('{"done": true, "reason": "ok"}')
        result = await KanbanCompletionVerifier().verify(_make_task("check"), "x" * 5000)
        assert result.passed is False
        assert result.outcome == VerificationOutcome.QUALITY_FAILED
        assert "evidence budget" in (result.reason or "")
        assert "truncated" in (result.reason or "")
        mock_load_llm.return_value.ainvoke.assert_not_awaited()
        assert "exceeds judge budget" in str(result.evidence[-1]["detail"])

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    async def test_empty_result_evidence_is_rejected(self, mock_load_llm: AsyncMock) -> None:
        mock_load_llm.return_value = _mock_platform_llm('{"done": true, "reason": "ok"}')
        result = await KanbanCompletionVerifier().verify(_make_task("check"), "   ")
        assert result.passed is False
        assert "unreadable" in (result.reason or "")
        mock_load_llm.return_value.ainvoke.assert_not_awaited()

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    async def test_semantic_judge_produces_structured_comments(self, mock_load_llm: AsyncMock) -> None:
        mock_load_llm.return_value = _mock_platform_llm(
            '{"done": false, "reason": "Missing error handling", "comments": ['
            '{"severity": "critical", "message": "Unhandled exception in verifier", "target_path": "app/main.py", "line_range": "20-30", "fix_suggestion": "Wrap in try-except"},'
            '{"severity": "warning", "message": "Variable unused", "target_path": "app/main.py"}'
            "]}"
        )
        result = await KanbanCompletionVerifier().verify(_make_task("Handle all exceptions"), "I did the job")
        assert result.passed is False
        assert result.reason == "Missing error handling"
        assert len(result.comments) == 2
        assert result.comments[0] == {
            "severity": "critical",
            "message": "Unhandled exception in verifier",
            "target_path": "app/main.py",
            "line_range": "20-30",
            "fix_suggestion": "Wrap in try-except",
        }
        assert result.comments[1] == {
            "severity": "warning",
            "message": "Variable unused",
            "target_path": "app/main.py",
        }

    @pytest.mark.asyncio
    @patch("app.services.agent.platform_config.load_platform_llm", new_callable=AsyncMock)
    async def test_external_cli_nonempty_reply_is_not_acceptance_pass(self, mock_load_llm: AsyncMock) -> None:
        mock_load_llm.return_value = _mock_platform_llm('{"done": false, "reason": "criteria not met"}')
        task = _make_task("must satisfy criteria", external_agent="claude")
        result = await KanbanCompletionVerifier().verify(task, "I finished the task")
        assert result.passed is False
        assert result.outcome == VerificationOutcome.QUALITY_FAILED
