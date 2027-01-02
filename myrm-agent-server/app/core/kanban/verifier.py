"""Kanban completion verifier — fail-closed hallucination gate.

Implements the harness CompletionVerifier protocol. Determines whether a task truly completed its stated objective before
allowing the dispatcher to mark it COMPLETED or IN_REVIEW.

Verification strategy (layered, fail-closed):
1. No criteria configured → UNCONFIGURED pass-through, recorded explicitly
2. Structured criteria list → shell criteria first (bound to candidate directory + repo/version/commit evidence), then
   semantic criteria (LLM judge) only if all shell criteria pass
3. Plain-text criteria → LLM semantic judge only
4. Judge replies are parsed as one strict JSON object with native bool `done`; truncated/unreadable evidence rejects,
   and judge timeout/exception/invalid verdict classifies as JUDGE_UNAVAILABLE so the dispatcher can retry semantics or
   hand the preserved worker result to a human without re-running the worker.

[INPUT]
- myrm_agent_harness.toolkits.kanban.types::KanbanTask, VerificationOutcome, VerificationResult (POS: Domain entity and result type)
- myrm_agent_harness.agent.goals.verification.base::ReviewComment, ReviewSeverity, VerificationResult (POS: Structured review feedback and criterion result)
- myrm_agent_harness.agent.goals.verification.shell::ShellCriterion (POS: Sandbox shell verifier bound to candidate directory/version)
- app.services.agent.platform_config::load_platform_llm (POS: WebUI 默认 wire-aware 对话模型)
- app.core.utils.chat_utils::extract_answer_text (POS: LangChain 响应文本提取，含 reasoning 回退)
- app.core.kanban.criteria::parse_criteria (POS: 共享严格条件解析)
- app.core.kanban.judge_verdict::parse_strict_verdict (POS: 严格单对象判官 JSON 解析)
- app.core.kanban.verification_target::VerificationTarget, resolve_verification_target (POS: 候选目录与仓/版本上下文解析)
- app.core.kanban.verifier_support::_trim_result_for_judge, _target_record, _criteria_evidence (POS: 判官预算截断与证据记录 helper)

[OUTPUT]
- KanbanCompletionVerifier: Server-side CompletionVerifier implementation.
- _trim_result_for_judge, _parse_criteria: 保留给测试与解析契约的 helper。

[POS]
Kanban completion verifier — fail-closed hallucination gate with strict JSON verdicts, evidence coverage and version
binding, shell-result reuse scoped to one dispatcher verification cycle, infrastructure-fault mapping to
judge-unavailable, and explicit unconfigured / quality-failed / judge-unavailable outcomes.
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from myrm_agent_harness.agent.goals.verification.base import (
    ReviewComment,
    ReviewSeverity,
)
from myrm_agent_harness.agent.goals.verification.base import (
    VerificationResult as CriterionVerificationResult,
)
from myrm_agent_harness.agent.goals.verification.shell import ShellCriterion
from myrm_agent_harness.toolkits.kanban.types import (
    KanbanTask,
    VerificationOutcome,
    VerificationResult,
)

from app.core.kanban.criteria import CriteriaValidationError, _parse_criteria, parse_criteria
from app.core.kanban.judge_verdict import VerdictParseError, parse_strict_verdict
from app.core.kanban.verification_target import VerificationTarget, resolve_verification_target
from app.core.kanban.verifier_support import (
    _JUDGE_RESULT_BUDGET,
    _criteria_evidence,
    _target_record,
    _trim_result_for_judge,
)
from app.core.utils.chat_utils import extract_answer_text

logger = logging.getLogger(__name__)
__all__ = ["KanbanCompletionVerifier", "_parse_criteria", "_trim_result_for_judge"]

_SHELL_CACHE_MAX_ENTRIES = 128

_ShellCache = OrderedDict[str, tuple[CriterionVerificationResult, list[dict[str, object]]]]


class KanbanCompletionVerifier:
    """Server-side implementation of the CompletionVerifier protocol.

    Layered verification: shell criteria first (objective, zero LLM cost),
    then semantic criteria (LLM judge) only when shell criteria all pass.
    Passed shell results are cached only inside one dispatcher ``verification_cycle`` (a single worker run's judge
    retries), so a retry never re-runs an unchanged ShellCriterion while a new worker run always re-verifies.
    """

    def __init__(self, *, default_workdir: str | None = None) -> None:
        self._default_workdir = default_workdir
        self._shell_cache: ContextVar[_ShellCache | None] = ContextVar(
            f"kanban_shell_cache_{id(self)}",
            default=None,
        )

    @contextmanager
    def verification_cycle(self) -> Iterator[None]:
        """Scope shell-result reuse to one dispatcher verification/retry cycle."""
        token = self._shell_cache.set(OrderedDict())
        try:
            yield
        finally:
            self._shell_cache.reset(token)

    async def verify(self, task: KanbanTask, result: str) -> VerificationResult:
        """Verify task completion with layered shell + semantic strategy."""
        raw = task.metadata.get("completion_criteria")
        if raw is None:
            return VerificationResult(passed=True, outcome=VerificationOutcome.UNCONFIGURED)

        try:
            parsed = parse_criteria(raw)
        except CriteriaValidationError as exc:
            target = await resolve_verification_target(task, self._default_workdir)
            evidence = _target_record(
                target,
                condition="completion_criteria",
                kind="configuration",
                passed=False,
                detail=str(exc),
            )
            return VerificationResult(
                passed=False,
                outcome=VerificationOutcome.JUDGE_UNAVAILABLE,
                reason=f"Invalid completion_criteria: {exc}",
                error_logs=str(exc),
                evidence=[evidence],
                retryable=False,
            )

        target = await resolve_verification_target(task, self._default_workdir)
        if not target.readable:
            evidence = _target_record(
                target,
                condition="candidate_directory",
                kind="evidence",
                passed=False,
                detail=target.detail,
            )
            return VerificationResult(
                passed=False,
                outcome=VerificationOutcome.QUALITY_FAILED,
                reason=f"Verification evidence unreadable: {target.detail}",
                error_logs=target.detail,
                evidence=[evidence],
                retryable=False,
            )

        shell_evidence: list[dict[str, object]] = []
        cache = self._shell_cache.get()
        local_cache: _ShellCache = cache if cache is not None else OrderedDict()
        shell_failure = await self._run_shell_criteria(task, parsed.shell_configs, target, shell_evidence, local_cache)
        if shell_failure is not None:
            return shell_failure

        if parsed.semantic_texts:
            return await self._judge_completion(task, result, "; ".join(parsed.semantic_texts), target, shell_evidence)

        return VerificationResult(passed=True, outcome=VerificationOutcome.PASSED, evidence=shell_evidence)

    def _shell_cache_key(self, task: KanbanTask, cfg: dict[str, object], target: VerificationTarget) -> str:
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

    async def _run_shell_criteria(
        self,
        task: KanbanTask,
        configs: tuple[dict[str, object], ...],
        target: VerificationTarget,
        shell_evidence: list[dict[str, object]],
        cache: _ShellCache,
    ) -> VerificationResult | None:
        """Execute shell criteria in order, reusing cached passed results within the current verification cycle."""
        for cfg in configs:
            command = str(cfg["command"])
            raw_timeout = cfg.get("timeout_seconds", 60)
            timeout = raw_timeout if isinstance(raw_timeout, int) and not isinstance(raw_timeout, bool) else 60
            cache_key = self._shell_cache_key(task, cfg, target)
            cached = cache.get(cache_key)
            if cached is not None:
                cache.move_to_end(cache_key)
                shell_evidence.extend(dict(item) for item in cached[1])
                continue

            criterion = ShellCriterion(
                command=command,
                timeout_seconds=timeout,
                candidate_dir=target.directory,
                repo=target.repo,
                version=target.version,
                commit=target.commit,
            )
            try:
                vr = await criterion.verify()
            except Exception as exc:
                failure_evidence = _target_record(
                    target,
                    condition=f"shell: {command}",
                    kind="shell",
                    passed=False,
                    detail=f"shell verification error: {exc}",
                )
                return VerificationResult(
                    passed=False,
                    outcome=VerificationOutcome.JUDGE_UNAVAILABLE,
                    reason=f"Shell verification error: {exc}",
                    error_logs=str(exc),
                    evidence=[*shell_evidence, failure_evidence],
                    retryable=True,
                )
            fallback_evidence = _target_record(
                target,
                condition=f"shell: {command}",
                kind="shell",
                passed=vr.passed,
                detail=vr.reason or "",
            )
            record = _criteria_evidence(vr, fallback_evidence)
            if not vr.passed and bool(getattr(vr, "is_infra_fault", False)):
                comment = ReviewComment(
                    severity=ReviewSeverity.CRITICAL,
                    message=vr.reason or f"Shell verification unavailable: {command}",
                    fix_suggestion="Resolve the sandbox execution environment before retrying verification.",
                )
                return VerificationResult(
                    passed=False,
                    outcome=VerificationOutcome.JUDGE_UNAVAILABLE,
                    reason=f"Shell verification unavailable: {vr.reason or command}",
                    error_logs=vr.error_logs,
                    comments=[comment.to_dict()],
                    evidence=[*shell_evidence, *record],
                    retryable=True,
                )
            if not vr.passed:
                comment = ReviewComment(
                    severity=ReviewSeverity.CRITICAL,
                    message=f"Command failed: {command}",
                    fix_suggestion=f"Check terminal output and fix the root cause before retrying `{command}`",
                )
                return VerificationResult(
                    passed=False,
                    outcome=VerificationOutcome.QUALITY_FAILED,
                    reason=f"Shell verification failed: {command}",
                    error_logs=vr.error_logs,
                    comments=[comment.to_dict()],
                    evidence=[*shell_evidence, *record],
                    retryable=True,
                )
            cache[cache_key] = (vr, [dict(item) for item in record])
            if len(cache) > _SHELL_CACHE_MAX_ENTRIES:
                cache.popitem(last=False)
            shell_evidence.extend(record)
        return None

    async def _judge_completion(
        self,
        task: KanbanTask,
        result: str,
        criteria: str,
        target: VerificationTarget,
        shell_evidence: list[dict[str, object]],
    ) -> VerificationResult:
        """Run LLM judge to verify completion against criteria with strict verdict/evidence checks."""
        from langchain_core.messages import HumanMessage, SystemMessage

        from app.services.agent.platform_config import load_platform_llm

        condition = f"semantic: {criteria}"
        if not isinstance(result, str) or not result.strip():
            evidence = _target_record(
                target,
                condition=condition,
                kind="semantic",
                passed=False,
                detail="worker result is empty/unreadable",
            )
            return VerificationResult(
                passed=False,
                outcome=VerificationOutcome.QUALITY_FAILED,
                reason="Verification evidence unreadable: worker result is empty",
                evidence=[*shell_evidence, evidence],
                retryable=True,
            )
        if len(result) > _JUDGE_RESULT_BUDGET:
            evidence = _target_record(
                target,
                condition=condition,
                kind="semantic",
                passed=False,
                detail=f"result length {len(result)} exceeds judge budget {_JUDGE_RESULT_BUDGET}; middle evidence truncated",
            )
            comment = ReviewComment(
                severity=ReviewSeverity.CRITICAL,
                message="Worker result is too long to show complete evidence to the judge",
                fix_suggestion="Summarize the result concisely so all supporting evidence fits within the verification budget",
            )
            return VerificationResult(
                passed=False,
                outcome=VerificationOutcome.QUALITY_FAILED,
                reason=(
                    f"Result exceeds judge evidence budget ({_JUDGE_RESULT_BUDGET} chars); "
                    "truncated middle evidence cannot be verified"
                ),
                comments=[comment.to_dict()],
                evidence=[*shell_evidence, evidence],
                retryable=False,
            )

        system_prompt = (
            "You are a strict judge evaluating whether an autonomous agent has "
            "truly completed a task according to specific acceptance criteria.\n\n"
            f"Task: {task.title}\n"
            f"Description: {task.description or '(none)'}\n\n"
            f"Acceptance criteria:\n{criteria}\n\n"
            "Judge whether the agent's result satisfies ALL acceptance criteria.\n"
            "Reply ONLY with JSON: "
            '{"done": true/false, "reason": "one-sentence rationale", '
            '"comments": [{"severity": "critical"|"warning"|"info", "message": "description", '
            '"target_path": "optional/file.ext", "line_range": "optional 10-20", "fix_suggestion": "optional advice"}]}'
        )
        user_content = f"Agent's result:\n{_trim_result_for_judge(result)}"

        try:
            llm = await load_platform_llm(streaming=False, temperature=0.0)
            response = await llm.ainvoke(
                [SystemMessage(content=system_prompt), HumanMessage(content=user_content)],
            )
            raw = extract_answer_text(response).strip()
        except Exception as exc:
            logger.error("Kanban completion verification failed: %s", exc)
            evidence = _target_record(
                target,
                condition=condition,
                kind="semantic",
                passed=False,
                detail=f"judge call failed: {exc}",
            )
            return VerificationResult(
                passed=False,
                outcome=VerificationOutcome.JUDGE_UNAVAILABLE,
                reason="Verification judge call failed",
                error_logs=str(exc),
                comments=[
                    ReviewComment(
                        severity=ReviewSeverity.CRITICAL,
                        message=f"Verification judge call failed: {exc}",
                    ).to_dict()
                ],
                evidence=[*shell_evidence, evidence],
                retryable=True,
            )

        try:
            verdict = parse_strict_verdict(raw)
        except VerdictParseError as exc:
            logger.warning("Invalid judge verdict for task %s: %s", task.task_id[:8], exc)
            evidence = _target_record(
                target,
                condition=condition,
                kind="semantic",
                passed=False,
                detail=f"invalid judge verdict: {exc}",
            )
            return VerificationResult(
                passed=False,
                outcome=VerificationOutcome.JUDGE_UNAVAILABLE,
                reason=f"Invalid judge verdict: {exc}",
                error_logs=raw[:2000],
                evidence=[*shell_evidence, evidence],
                retryable=True,
            )

        done = verdict.done
        reason = verdict.reason
        comments = [ReviewComment.from_dict(rc) for rc in verdict.comments]
        if not done and not comments and reason:
            comments.append(ReviewComment(severity=ReviewSeverity.CRITICAL, message=reason))
        evidence = _target_record(
            target,
            condition=condition,
            kind="semantic",
            passed=done,
            detail=reason,
        )
        return VerificationResult(
            passed=done,
            outcome=VerificationOutcome.PASSED if done else VerificationOutcome.QUALITY_FAILED,
            reason=reason,
            comments=[c.to_dict() for c in comments],
            evidence=[*shell_evidence, evidence],
            retryable=False,
        )
