"""Kanban completion verifier — hallucination gate.

Implements the harness CompletionVerifier protocol. Determines whether a
task truly completed its stated objective before allowing the dispatcher
to mark it as COMPLETED.

Verification strategy (layered):
1. No criteria configured → skip verification (pass-through)
2. Structured criteria list → execute shell + semantic criteria in order
   - Shell criteria run first (zero LLM cost, objective check)
   - Any shell failure → immediate reject (skip semantic)
   - Semantic criteria → LLM judge (only if all shell criteria pass)
3. Plain-text criteria → LLM semantic judge only

[INPUT]
- myrm_agent_harness.toolkits.kanban.types::KanbanTask, VerificationResult (POS: Domain entity; the result type of the CompletionVerifier protocol)
- myrm_agent_harness.agent.goals.verification.base::ReviewComment, ReviewSeverity (POS: Structured review feedback; serialized into the result's comments)
- myrm_agent_harness.agent.goals.verification.shell::ShellCriterion (POS: Sandbox shell verifier)
- app.services.agent.platform_config::load_platform_llm (POS: WebUI 默认 wire-aware 对话模型)
- app.core.utils.chat_utils::extract_answer_text (POS: LangChain 响应文本提取，含 reasoning 回退)
- app.core.utils.chat_utils::parse_judge_json (POS: judge JSON 解析)

[OUTPUT]
- KanbanCompletionVerifier: Server-side CompletionVerifier implementation.

[POS]
Kanban completion verifier — hallucination gate.
"""

from __future__ import annotations

import logging

from myrm_agent_harness.agent.goals.verification.base import ReviewComment, ReviewSeverity
from myrm_agent_harness.agent.goals.verification.shell import ShellCriterion
from myrm_agent_harness.toolkits.kanban.types import KanbanTask, VerificationResult

from app.core.utils.chat_utils import extract_answer_text, parse_judge_json

logger = logging.getLogger(__name__)

# Budget for the judge's view of the agent result. Long outputs are sampled
# from both ends — the head carries execution context while the tail usually
# holds final confirmations (test results, produced files) that would be lost
# by a head-only slice.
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


def _parse_criteria(
    raw: object,
) -> tuple[list[dict[str, object]], list[str]]:
    """Parse completion_criteria into (shell_configs, semantic_texts).

    Supports two formats:
    - Plain string: treated as a single semantic criterion
    - Structured list: ``[{"type": "shell", "command": "..."}, {"type": "semantic", "criteria": "..."}]``
    """
    if isinstance(raw, str) and raw.strip():
        return [], [raw.strip()]

    if not isinstance(raw, list) or not raw:
        return [], []

    shell_configs: list[dict[str, object]] = []
    semantic_texts: list[str] = []

    for item in raw:
        if isinstance(item, str):
            if item.strip():
                semantic_texts.append(item.strip())
            continue
        if not isinstance(item, dict):
            continue
        crit_type = item.get("type", "")
        if crit_type == "shell":
            command = item.get("command")
            if isinstance(command, str) and command.strip():
                shell_configs.append(item)
        elif crit_type == "semantic":
            criteria = item.get("criteria")
            if isinstance(criteria, str) and criteria.strip():
                semantic_texts.append(criteria.strip())

    return shell_configs, semantic_texts


class KanbanCompletionVerifier:
    """Server-side implementation of the CompletionVerifier protocol.

    Layered verification: shell criteria first (objective, zero LLM cost),
    then semantic criteria (LLM judge) only when shell criteria all pass.
    """

    async def verify(self, task: KanbanTask, result: str) -> VerificationResult:
        """Verify task completion with layered shell + semantic strategy."""
        raw = task.metadata.get("completion_criteria")
        if raw is None:
            return VerificationResult(passed=True)

        shell_configs, semantic_texts = _parse_criteria(raw)
        if not shell_configs and not semantic_texts:
            return VerificationResult(passed=True)

        shell_failure = await self._run_shell_criteria(shell_configs)
        if shell_failure is not None:
            return shell_failure

        if semantic_texts:
            combined = "; ".join(semantic_texts)
            return await self._judge_completion(task, result, combined)

        return VerificationResult(passed=True)

    async def _run_shell_criteria(
        self,
        configs: list[dict[str, object]],
    ) -> VerificationResult | None:
        """Execute shell criteria in order. Returns first failure or None."""
        for cfg in configs:
            command = str(cfg.get("command", ""))
            raw_timeout: object = cfg.get("timeout_seconds", 60)
            try:
                timeout = int(raw_timeout)  # type: ignore[call-overload]
            except (TypeError, ValueError):
                timeout = 60
            criterion = ShellCriterion(command=command, timeout_seconds=timeout)
            vr = await criterion.verify()
            if not vr.passed:
                comment = ReviewComment(
                    severity=ReviewSeverity.CRITICAL,
                    message=f"Command failed: {command}",
                    fix_suggestion=f"Check terminal output and fix the root cause before retrying `{command}`",
                )
                return VerificationResult(
                    passed=False,
                    reason=f"Shell verification failed: {command}",
                    error_logs=vr.error_logs,
                    comments=[comment.to_dict()],
                )
        return None

    async def _judge_completion(
        self,
        task: KanbanTask,
        result: str,
        criteria: str,
    ) -> VerificationResult:
        """Run LLM judge to verify completion against criteria."""
        from langchain_core.messages import HumanMessage, SystemMessage

        from app.services.agent.platform_config import load_platform_llm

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

            parsed = parse_judge_json(raw)
            if parsed is not None:
                done = bool(parsed.get("done", False))
                reason = str(parsed.get("reason", ""))
                raw_comments = parsed.get("comments")
                comments: list[ReviewComment] = []
                if isinstance(raw_comments, list):
                    for rc in raw_comments:
                        if isinstance(rc, dict):
                            comments.append(ReviewComment.from_dict(rc))

                # If judge rejected but gave no comments, generate a fallback critical comment
                if not done and not comments and reason:
                    comments.append(
                        ReviewComment(
                            severity=ReviewSeverity.CRITICAL,
                            message=reason,
                        )
                    )

                return VerificationResult(passed=done, reason=reason, comments=[c.to_dict() for c in comments])

            lower = raw.lower()
            is_pass = lower.startswith("pass") or '"done": true' in lower or '"done":true' in lower
            comments_fallback: list[ReviewComment] = []
            if not is_pass and raw:
                comments_fallback.append(
                    ReviewComment(
                        severity=ReviewSeverity.CRITICAL,
                        message=raw[:200],
                    )
                )
            return VerificationResult(passed=is_pass, reason=raw, comments=[c.to_dict() for c in comments_fallback])

        except Exception as exc:
            logger.error("Kanban completion verification failed: %s", exc)
            return VerificationResult(
                passed=False,
                reason="Verification judge call failed",
                error_logs=str(exc),
                comments=[
                    ReviewComment(
                        severity=ReviewSeverity.CRITICAL,
                        message=f"Verification judge call failed: {exc}",
                    ).to_dict()
                ],
            )
