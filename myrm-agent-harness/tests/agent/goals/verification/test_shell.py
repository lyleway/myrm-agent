from unittest.mock import AsyncMock, patch

import pytest

from myrm_agent_harness.agent.goals.verification.shell import ShellCriterion
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionResult

# [POS] tests/agent/goals/verification/test_shell.py — ShellCriterion sandbox/evidence/version-context contract.


@pytest.fixture
def mock_executor():
    with patch("myrm_agent_harness.agent.goals.verification.shell.get_executor") as mock_get:
        executor = AsyncMock()
        mock_get.return_value = executor
        yield executor


@pytest.mark.asyncio
async def test_shell_criterion_success(mock_executor):
    mock_executor.execute_bash.return_value = ExecutionResult(exit_code=0, stdout="success", stderr="")

    criterion = ShellCriterion(command="echo success")
    result = await criterion.verify()

    assert result.passed is True
    mock_executor.execute_bash.assert_called_once()
    context = mock_executor.execute_bash.call_args[0][0]
    assert context.code == "echo success"
    assert context.timeout == 60


@pytest.mark.asyncio
async def test_shell_criterion_failure(mock_executor):
    mock_executor.execute_bash.return_value = ExecutionResult(exit_code=1, stdout="", stderr="command not found")

    criterion = ShellCriterion(command="invalid_cmd")
    result = await criterion.verify()

    assert result.passed is False
    assert "invalid_cmd" in result.reason
    assert "command not found" in result.error_logs


@pytest.mark.asyncio
async def test_shell_criterion_no_executor():
    with patch("myrm_agent_harness.agent.goals.verification.shell.get_executor", return_value=None):
        criterion = ShellCriterion(command="echo success")
        result = await criterion.verify()

        assert result.passed is False
        assert "Sandbox executor not found" in result.reason
        assert result.fault_kind == "INFRA_ENVIRONMENT_FAILURE"
        assert result.is_infra_fault is True


@pytest.mark.asyncio
async def test_shell_criterion_executor_creation_failure_is_infra_fault(tmp_path):
    with (
        patch("myrm_agent_harness.agent.goals.verification.shell.get_executor", return_value=None),
        patch(
            "myrm_agent_harness.toolkits.code_execution.factory.create_executor",
            side_effect=RuntimeError("sandbox unavailable"),
        ),
    ):
        criterion = ShellCriterion(command="echo success", candidate_dir=str(tmp_path))
        result = await criterion.verify()

    assert result.passed is False
    assert result.is_infra_fault is True
    assert "sandbox unavailable" in (result.error_logs or "")


@pytest.mark.asyncio
async def test_shell_criterion_execution_exception_is_infra_fault(mock_executor):
    mock_executor.execute_bash.side_effect = ConnectionError("daemon down")

    result = await ShellCriterion(command="echo success").verify()

    assert result.passed is False
    assert result.fault_kind == "INFRA_ENVIRONMENT_FAILURE"
    assert result.is_infra_fault is True


def test_shell_criterion_from_dict():
    data = {"type": "shell", "command": "pytest", "timeout_seconds": 120}
    criterion = ShellCriterion.from_dict(data)
    assert criterion.command == "pytest"
    assert criterion.timeout_seconds == 120


@pytest.mark.asyncio
async def test_shell_criterion_records_candidate_directory_and_version_context(mock_executor):
    mock_executor.execute_bash.return_value = ExecutionResult(exit_code=0, stdout="ok", stderr="")

    criterion = ShellCriterion(
        command="echo ok",
        candidate_dir="/tmp/candidate",
        repo="/tmp/repo",
        version="main",
        commit="abc123",
    )
    result = await criterion.verify()

    assert result.passed is True
    context = mock_executor.execute_bash.call_args[0][0]
    assert context.work_dir == "/tmp/candidate"
    assert context.workspace_root == "/tmp/candidate"
    assert context.enter_work_dir is True
    evidence = result.evidence[0].to_dict()
    assert evidence["repo"] == "/tmp/repo"
    assert evidence["version"] == "main"
    assert evidence["commit"] == "abc123"
    assert evidence["directory"] == "/tmp/candidate"
    assert evidence["condition"] == "shell: echo ok"
    assert evidence["passed"] is True
    assert result.to_dict()["evidence"] == [evidence]


def test_shell_criterion_accepts_version_context_mapping(mock_executor):
    criterion = ShellCriterion(
        command="echo ok",
        candidate_dir="/tmp/candidate",
        version_context={"repo": "/tmp/repo", "branch": "dev", "sha": "def456"},
    )
    assert (criterion.repo, criterion.version, criterion.commit) == ("/tmp/repo", "dev", "def456")
    assert criterion.candidate_dir == "/tmp/candidate"
