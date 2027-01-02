"""Shell execution acceptance criterion.

[INPUT]
- toolkits.code_execution.executors.base::CodeExecutor, get_executor (POS: Sandbox executor acquisition)
- toolkits.code_execution.executors.models::ExecutionContext (POS: Execution parameters)
- toolkits.code_execution.factory::create_executor (POS: Scoped fallback executor when no run executor is bound)
- .fault_attribution::FaultCategory, classify_fault (POS: Infrastructure vs code-defect failure classification)
- .base::BaseCriterion, VerificationEvidence, VerificationResult (POS: Base classes)

[OUTPUT]
- ShellCriterion: Verifies success by executing a shell command in the candidate directory and records repo/version/commit evidence.

[POS]
Provides sandbox-isolated command verification with timeouts to prevent infinite loops, binds each run to an explicit
candidate directory/version context, and records the actual evidence on the result.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import TYPE_CHECKING

from myrm_agent_harness.agent.goals.verification.base import (
    BaseCriterion,
    ReviewComment,
    ReviewSeverity,
    VerificationEvidence,
    VerificationResult,
)
from myrm_agent_harness.agent.goals.verification.fault_attribution import FaultCategory, classify_fault
from myrm_agent_harness.toolkits.code_execution.executors.base import CodeExecutor, get_executor
from myrm_agent_harness.toolkits.code_execution.executors.models import ExecutionContext

if TYPE_CHECKING:
    from myrm_agent_harness.agent.goals.protocols import GoalProvider


class ShellCriterion(BaseCriterion):
    """Verifies completion by executing a shell command in the candidate directory."""

    def __init__(
        self,
        command: str,
        timeout_seconds: int = 60,
        *,
        candidate_dir: str | None = None,
        repo: str | None = None,
        version: str | None = None,
        commit: str | None = None,
        version_context: Mapping[str, str] | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)
        self.command = command
        self.timeout_seconds = timeout_seconds
        self.candidate_dir = candidate_dir
        self.repo = repo
        self.version = version
        self.commit = commit
        if version_context is not None:
            self.repo = self.repo or version_context.get("repo")
            self.version = self.version or version_context.get("version") or version_context.get("branch")
            self.commit = self.commit or version_context.get("commit") or version_context.get("sha")

    def _evidence(self, *, passed: bool, detail: str = "") -> VerificationEvidence:
        return VerificationEvidence(
            condition=f"shell: {self.command}",
            passed=passed,
            kind="shell",
            repo=self.repo,
            version=self.version,
            commit=self.commit,
            directory=self.candidate_dir,
            detail=detail,
        )

    async def verify(self, goal_provider: GoalProvider | None = None) -> VerificationResult:
        del goal_provider
        executor = get_executor()
        fallback_executor: CodeExecutor | None = None
        if executor is None and self.candidate_dir and os.path.isdir(self.candidate_dir):
            from myrm_agent_harness.toolkits.code_execution.factory import create_executor

            try:
                fallback_executor = create_executor()
                fallback_executor.bind_workspace(self.candidate_dir)
                executor = fallback_executor
            except Exception as exc:
                evidence = self._evidence(passed=False, detail=f"Scoped executor unavailable: {exc}")
                return VerificationResult(
                    passed=False,
                    criterion_label=self.command,
                    reason="System Error: Sandbox executor not found. Cannot verify.",
                    error_logs=str(exc),
                    evidence=[evidence],
                    fault_kind=FaultCategory.INFRA_ENVIRONMENT_FAILURE.value,
                    fault_guidance="Resolve the sandbox execution environment rather than modifying application code.",
                )
        if not executor:
            evidence = self._evidence(passed=False, detail="Missing execution environment")
            return VerificationResult(
                passed=False,
                criterion_label=self.command,
                reason="System Error: Sandbox executor not found. Cannot verify.",
                error_logs="Missing execution environment.",
                evidence=[evidence],
                fault_kind=FaultCategory.INFRA_ENVIRONMENT_FAILURE.value,
                fault_guidance="Resolve the sandbox execution environment rather than modifying application code.",
            )

        context = self._build_context()
        try:
            result = await executor.execute_bash(context)
            if result.exit_code == 0:
                evidence = self._evidence(passed=True, detail=f"exit code {result.exit_code}")
                return VerificationResult(passed=True, criterion_label=self.command, evidence=[evidence])

            error_msg = f"Command failed with exit code {result.exit_code}.\n"
            if result.stdout:
                error_msg += f"Stdout:\n{result.stdout}\n"
            if result.stderr:
                error_msg += f"Stderr:\n{result.stderr}\n"

            fault_res = classify_fault(
                command=self.command,
                exit_code=result.exit_code if result.exit_code is not None else 1,
                stdout=result.stdout or "",
                stderr=result.stderr or "",
            )

            comments = []
            if fault_res.is_infra_fault and fault_res.guidance:
                comments.append(
                    ReviewComment(
                        message=fault_res.guidance,
                        severity=ReviewSeverity.CRITICAL,
                        fix_suggestion="Resolve infrastructure/environment issue rather than modifying application code.",
                    )
                )

            evidence = self._evidence(passed=False, detail=f"exit code {result.exit_code}")
            return VerificationResult(
                passed=False,
                criterion_label=self.command,
                reason=f"Shell command failed: {self.command}",
                error_logs=error_msg,
                comments=comments,
                fault_kind=fault_res.kind.value,
                fault_guidance=fault_res.guidance,
                evidence=[evidence],
            )
        except Exception as e:
            fault_res = classify_fault(
                command=self.command,
                exit_code=-1,
                exception=e,
            )
            comments = [
                ReviewComment(
                    message=fault_res.guidance or f"Verification execution error: {e}",
                    severity=ReviewSeverity.CRITICAL,
                    fix_suggestion="Resolve environment execution issue.",
                )
            ]

            evidence = self._evidence(passed=False, detail=f"exception: {e}")
            return VerificationResult(
                passed=False,
                criterion_label=self.command,
                reason=f"Failed to execute verification command: {self.command}",
                error_logs=str(e),
                comments=comments,
                fault_kind=FaultCategory.INFRA_ENVIRONMENT_FAILURE.value,
                fault_guidance=fault_res.guidance,
                evidence=[evidence],
            )
        finally:
            if fallback_executor is not None:
                await fallback_executor.close()

    def _build_context(self) -> ExecutionContext:
        if not self.candidate_dir:
            return ExecutionContext(code=self.command, timeout=self.timeout_seconds)
        return ExecutionContext(
            code=self.command,
            timeout=self.timeout_seconds,
            work_dir=self.candidate_dir,
            workspace_root=self.candidate_dir,
            enter_work_dir=True,
        )

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> ShellCriterion:
        raw_dir = data.get("candidate_dir", data.get("directory"))
        raw_version_context = data.get("version_context")
        version_context = (
            {str(key): str(value) for key, value in raw_version_context.items()}
            if isinstance(raw_version_context, dict)
            else None
        )
        raw_timeout = data.get("timeout_seconds", 60)
        if not isinstance(raw_timeout, int) or isinstance(raw_timeout, bool) or raw_timeout <= 0:
            raise ValueError("timeout_seconds must be a positive integer")
        return cls(
            command=str(data["command"]),
            timeout_seconds=raw_timeout,
            candidate_dir=str(raw_dir) if raw_dir else None,
            repo=str(data["repo"]) if data.get("repo") else None,
            version=str(data["version"]) if data.get("version") else None,
            commit=str(data["commit"]) if data.get("commit") else None,
            version_context=version_context,
        )
