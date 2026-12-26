"""[INPUT]
- .shared::_emit_loop_guard_event (POS: 共用事件)
- agent.middlewares.tooling._tool_helpers (POS: 无状态助手)
- agent.security.guards.context_budget (POS: 会话级上下文预算)
- agent.security.guards.loop_guard (POS: 会话级循环检测)
- semantic_failure_sniffer (POS: 语义失败嗅探)
- agent.security.audit::record_decision (POS: 安全审计)
- utils.text_sanitizer::encodable_text (POS: 只把孤立代理项换成 U+FFFD、使文本可被 UTF-8 编码的修复)

[OUTPUT]
- run_post_call_guards: 编码规整、预算截断、投毒检测、污点、hook 校验与循环记录

[POS]
`_tool_guards/` 的调用后阶段；只改工具结果，不阻止调用。结果进入对话的第一步先让文本可被 UTF-8 编码，
其后的哈希、落盘、日志都只处理模型调用之后同样会发出的文本。
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import ToolMessage

from myrm_agent_harness.agent.middlewares.tooling._tool_helpers import (
    apply_validation_result,
    build_hook_failure_result,
    check_tool_result_pii,
    emit_archive_restore_block_status,
    emit_hook_failure_event,
    extract_text_content,
    run_content_validation,
)
from myrm_agent_harness.agent.middlewares.tooling.semantic_failure_sniffer import (
    elevate_semantic_failure_observation,
    sniff_semantic_failure,
)
from myrm_agent_harness.agent.security.audit import record_decision
from myrm_agent_harness.agent.security.guards.context_budget import (
    BudgetAction,
    get_context_budget_guard,
)
from myrm_agent_harness.agent.security.guards.loop_guard import CallRecord, LoopAction, LoopGuard
from myrm_agent_harness.agent.security.guards.loop_guard.types import ITERATION_BUDGET_KIND
from myrm_agent_harness.utils.logger_utils import get_agent_logger
from myrm_agent_harness.utils.text_sanitizer import encodable_text

from .shared import _emit_loop_guard_event

logger = get_agent_logger(__name__)


def _with_encodable_content(result: ToolMessage) -> ToolMessage:
    """*result* itself when all its text can be encoded as UTF-8, else a copy whose lone surrogates became ``U+FFFD``.

    A tool can hand back text with lone surrogates (a file name that was not valid UTF-8). The loop guard's result
    hash and the file an over-budget result is persisted to both encode strictly as UTF-8 and would raise on it; the
    model call replaces the surrogates the same way later, so the conversation holds what is sent either way.
    """
    content = result.content
    if isinstance(content, str):
        cleaned = encodable_text(content)
        return result if cleaned is content else result.model_copy(update={"content": cleaned})

    blocks: list[str | dict[str, object]] = []
    changed = False
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            scrubbed = encodable_text(text) if isinstance(text, str) else text
            if scrubbed is not text:
                block = {**block, "text": scrubbed}
                changed = True
        blocks.append(block)
    return result.model_copy(update={"content": blocks}) if changed else result


async def run_post_call_guards(
    result: ToolMessage | Any,
    tool_name: str,
    tool_call_id: str,
    tool_args: dict[str, object],
    loop_guard: LoopGuard,
    loop_verdict: Any,
    steering_token: Any,
    call_record: CallRecord | None = None,
) -> ToolMessage | Any:
    """Execute all post-call guards on a ToolMessage. Returns (possibly modified) result.

    ``call_record`` is the loop-guard record the pre-call phase opened for this call; the result and the
    verification category are written to it, not to whichever record is latest by now. Without one the result
    goes to the latest record and no verification category is recorded.
    """
    from myrm_agent_harness.agent.hooks.executor import fire_hook
    from myrm_agent_harness.agent.hooks.types import HookEvent
    from myrm_agent_harness.agent.streaming.types import AgentEventType

    if steering_token and steering_token.has_pending:
        steering_token.activate()

    if not isinstance(result, ToolMessage):
        return result

    result = _with_encodable_content(result)
    result_text = extract_text_content(result.content)
    untruncated_text = result_text

    if not result_text.strip():
        result_text = "(no output)"
        result = ToolMessage(
            content=result_text,
            name=tool_name,
            tool_call_id=result.tool_call_id,
            status=result.status,
            additional_kwargs=result.additional_kwargs,
        )

    await emit_archive_restore_block_status(result_text, tool_name)

    # Semantic Failure Sniffer: Catch HTTP 200 pseudo-success business errors
    if result.status != "error":
        sniff_res = sniff_semantic_failure(
            result_text,
            tool_name=tool_name,
            tool_args=dict(tool_args),
        )
        if sniff_res.is_failure:
            elevated_content = elevate_semantic_failure_observation(sniff_res, result_text)
            extra_kwargs = dict(result.additional_kwargs or {})
            extra_kwargs["error_category"] = sniff_res.failure_type.value
            extra_kwargs["semantic_failure_reason"] = sniff_res.reason
            if sniff_res.extracted_code is not None:
                extra_kwargs["extracted_code"] = sniff_res.extracted_code
            result = ToolMessage(
                content=elevated_content,
                name=tool_name,
                tool_call_id=result.tool_call_id,
                status="error",
                additional_kwargs=extra_kwargs,
            )
            result_text = elevated_content

    from myrm_agent_harness.agent.middlewares.tooling._mutation_verifier import (
        record_mutation_result,
    )

    record_mutation_result(
        tool_name=tool_name,
        tool_args=dict(tool_args),
        is_error=(result.status == "error"),
        error_content=result_text if result.status == "error" else None,
    )

    budget_guard = get_context_budget_guard()
    budget_verdict = budget_guard.check_and_truncate(result_text, tool_name)
    if budget_verdict.action == BudgetAction.PERSISTED:
        record_decision(tool_name, "CONTEXT_PERSISTED", budget_verdict.reason, tool_call_id=tool_call_id)
        logger.info(
            "Context budget persisted: %s -> %s",
            tool_name,
            budget_verdict.persisted_path,
        )
        if budget_verdict.evicted_ref:
            from myrm_agent_harness.agent.context_management.infra.evicted import (
                emit_evicted_ref,
            )

            await emit_evicted_ref(
                budget_verdict.evicted_ref,
                tool_name=tool_name,
                tool_call_id=result.tool_call_id,
                preview_stdout=(budget_verdict.content if isinstance(budget_verdict.content, str) else None),
                stored_chars=budget_verdict.stored_chars,
                total_lines=budget_verdict.total_lines,
                storage_truncated=budget_verdict.storage_truncated,
            )
        result = ToolMessage(
            content=budget_verdict.content,
            name=tool_name,
            tool_call_id=result.tool_call_id,
            status=result.status,
            additional_kwargs=result.additional_kwargs,
        )
        result_text = budget_verdict.content
    elif budget_verdict.action == BudgetAction.TRUNCATED:
        record_decision(tool_name, "CONTEXT_TRUNCATED", budget_verdict.reason, tool_call_id=tool_call_id)
        logger.warning("Context budget truncated: %s -- %s", tool_name, budget_verdict.reason)
        result = ToolMessage(
            content=budget_verdict.content,
            name=tool_name,
            tool_call_id=result.tool_call_id,
            status=result.status,
            additional_kwargs=result.additional_kwargs,
        )
        result_text = budget_verdict.content
    elif budget_verdict.action == BudgetAction.WARNING:
        logger.warning("Context budget warning: %s", budget_verdict.reason)

    validation = run_content_validation(result_text, tool_name)
    if validation is not None:
        logger.warning("Context poisoning [%s]: %s", tool_name, validation.reason)
        result = apply_validation_result(result, validation, tool_name)

    from myrm_agent_harness.agent.security.guards.taint_tracker import get_taint_tracker
    from myrm_agent_harness.agent.security.guards.url_provenance_gate import note_tool_provenance

    get_taint_tracker().record_tool_output(tool_name, tool_input=tool_args)
    note_tool_provenance(tool_name, tool_args, result_text)

    result, result_text = check_tool_result_pii(result, result_text, tool_name)

    from myrm_agent_harness.agent.workspace_rules.tracker import (
        check_and_append_rules,
    )

    rules_append = check_and_append_rules(tool_name, tool_args, result_text)
    if rules_append and isinstance(result.content, str):
        result = ToolMessage(
            content=f"{result.content}\n{rules_append}",
            name=tool_name,
            tool_call_id=result.tool_call_id,
            status=result.status,
            additional_kwargs=result.additional_kwargs,
        )
        result_text = extract_text_content(result.content)

    try:
        post_verdict = loop_guard.record_result(
            tool_name, tool_args, result_text, record=call_record, errored=result.status == "error"
        )
    except Exception as post_check_exc:
        from myrm_agent_harness.agent.errors.agent_errors import (
            RunawayCircuitBreakException,
            ToolStuckException,
        )

        if isinstance(post_check_exc, RunawayCircuitBreakException):
            logger.error(
                "RunawayCircuitBreakException triggered in unattended mode (post-result) [%s]: %s",
                tool_name,
                post_check_exc,
            )
            raise post_check_exc
        if isinstance(post_check_exc, ToolStuckException):
            logger.warning(
                "ToolStuckException raised during record_result [%s]: %s",
                tool_name,
                str(post_check_exc)[:200],
            )
        raise post_check_exc

    if post_verdict.action == LoopAction.BREAK:
        post_loop_kind = getattr(post_verdict, "loop_kind", None)
        if post_loop_kind == "sandbox_boundary":
            record_decision(tool_name, "SANDBOX_BOUNDARY_ESCALATE", post_verdict.reason, tool_call_id=tool_call_id)
            logger.warning("Sandbox boundary (post-call): %s -- %s", tool_name, post_verdict.reason)
            await _emit_loop_guard_event("sandbox_boundary", tool_name, post_loop_kind, "error")
        else:
            record_decision(tool_name, "LOOP_BREAK", post_verdict.reason, tool_call_id=tool_call_id)
            logger.warning("Loop output break: %s -- %s", tool_name, post_verdict.reason)
            await _emit_loop_guard_event("loop_guard_break", tool_name, post_loop_kind, "error")
    elif post_verdict.action == LoopAction.WARN:
        record_decision(tool_name, "LOOP_WARN", post_verdict.reason, tool_call_id=tool_call_id)
        logger.warning("Loop output warning: %s -- %s", tool_name, post_verdict.reason)
        await _emit_loop_guard_event("loop_guard_warn", tool_name, post_verdict.loop_kind, "warning")

    if tool_name == "bash_code_execute_tool" and call_record is not None:
        from myrm_agent_harness.agent.middlewares.completion.completion_guard.verification import tag_verification_call

        tag_verification_call(call_record, tool_args, untruncated_text)

    warnings: list[str] = []
    if loop_verdict.action == LoopAction.WARN or post_verdict.action == LoopAction.WARN:
        hint_verdict = loop_verdict if loop_verdict.backoff_hint else post_verdict
        if hint_verdict.backoff_hint:
            # A budget nudge reports the schedule; labelling it a loop would make the model drop useful searches.
            prefix = "Round budget:" if hint_verdict.loop_kind == ITERATION_BUDGET_KIND else "Loop detected:"
            warnings.append(f"{prefix} {hint_verdict.backoff_hint}")

    if warnings and isinstance(result.content, str):
        warning_text = "\n\n".join(warnings)
        result = ToolMessage(
            content=f"{result.content}\n\n{warning_text}",
            name=tool_name,
            tool_call_id=result.tool_call_id,
            status=result.status,
            additional_kwargs=result.additional_kwargs,
        )

    post_result_text = extract_text_content(result.content)
    post_hook_result = await fire_hook(
        HookEvent.POST_TOOL_USE,
        {
            "tool_name": tool_name,
            "tool_input": tool_args,
            "tool_output": post_result_text,
            "tool_call_id": tool_call_id,
        },
    )
    if post_hook_result.blocked or not post_hook_result.all_succeeded:
        result = build_hook_failure_result(result, post_hook_result, tool_name, tool_call_id, post_result_text)
        await emit_hook_failure_event(tool_name, post_hook_result, AgentEventType)

    return result
