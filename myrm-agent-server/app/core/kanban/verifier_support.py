"""Pure helper functions for the kanban completion verifier.

[INPUT]
- myrm_agent_harness.agent.goals.verification.base::ReviewComment, ReviewSeverity, VerificationResult (POS: review and criterion result types)
- myrm_agent_harness.toolkits.kanban.types::KanbanTask, VerificationOutcome, VerificationResult (POS: domain task and verifier result types)
- app.core.kanban.verification_target::VerificationTarget (POS: candidate directory + repo/version context)

[OUTPUT]
- _trim_result_for_judge, _target_record, _criteria_evidence, _shell_cache_key, _judge_unavailable_result, judgment budget constants

[POS]
Kanban 核验器的纯 helper 层：判官文本预算截断（保留给共享解析契约）、目标上下文证据记录、Shell 证据转换、Shell 缓存键与判官不可用结果构造。
"""

from __future__ import annotations

import json

from myrm_agent_harness.agent.goals.verification.base import (
    ReviewComment,
    ReviewSeverity,
)
from myrm_agent_harness.agent.goals.verification.base import (
    VerificationResult as CriterionVerificationResult,
)
from myrm_agent_harness.toolkits.kanban.types import (
    KanbanTask,
    VerificationOutcome,
    VerificationResult,
)

from app.core.kanban.verification_target import VerificationTarget

_JUDGE_RESULT_BUDGET = 3000
_JUDGE_RESULT_HEAD = 2000
_JUDGE_RESULT_TAIL = 1000


def _trim_result_for_judge(result: str) -> str:
    """Sample *result* for the judge, keeping head + tail context."""
    if len(result) <= _JUDGE_RESULT_BUDGET:
        return result
    head = result[:_JUDGE_RESULT_HEAD]
    tail = result[-_JUDGE_RESULT_TAIL:]
    return f"{head}\n...[truncated {len(result) - _JUDGE_RESULT_HEAD - _JUDGE_RESULT_TAIL} chars]...\n{tail}"


def _target_record(
    target: VerificationTarget,
    *,
    condition: str,
    kind: str,
    passed: bool,
    detail: str = "",
) -> dict[str, object]:
    return {
        "condition": condition,
        "passed": passed,
        "kind": kind,
        "repo": target.repo,
        "version": target.version,
        "commit": target.commit,
        "directory": target.directory,
        "detail": detail,
    }


def _criteria_evidence(result: CriterionVerificationResult, fallback: dict[str, object]) -> list[dict[str, object]]:
    if not result.evidence:
        return [fallback]
    return [item.to_dict() for item in result.evidence]


def _shell_cache_key(task: KanbanTask, cfg: dict[str, object], target: VerificationTarget) -> str:
    return json.dumps(
        {
            "task_id": task.task_id,
            "cfg": cfg,
            "directory": target.directory,
            "repo": target.repo,
            "version": target.version,
            "commit": target.commit,
        },
        sort_keys=True,
        ensure_ascii=True,
    )


def _judge_unavailable_result(
    target: VerificationTarget,
    *,
    condition: str,
    reason: str,
    error_logs: str,
    detail: str,
    shell_evidence: list[dict[str, object]],
) -> VerificationResult:
    evidence = _target_record(
        target,
        condition=condition,
        kind="semantic",
        passed=False,
        detail=detail,
    )
    return VerificationResult(
        passed=False,
        outcome=VerificationOutcome.JUDGE_UNAVAILABLE,
        reason=reason,
        error_logs=error_logs,
        comments=[
            ReviewComment(
                severity=ReviewSeverity.CRITICAL,
                message=f"{reason}: {error_logs}",
            ).to_dict()
        ],
        evidence=[*shell_evidence, evidence],
        retryable=True,
    )
