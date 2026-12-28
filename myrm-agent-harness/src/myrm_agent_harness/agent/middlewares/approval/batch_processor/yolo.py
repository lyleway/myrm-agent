"""[INPUT]
- myrm_agent_harness.agent.security.approval_reason::is_human_only (POS: The seam between the engine, which writes a reason once in English, and the cards (web, channel), which word the same decision in the viewer's language. The code is read by whoever renders the card; the text is never parsed. The same code tells the automatic approvers (YOLO mode, the AI security reviewer, an approval expiry) and the allowlist which asks are not theirs to answer, and the approval stages which ask is a write to an instruction file.)
- myrm_agent_harness.agent.security.audit::record_decision (POS: Security audit log — re-exported from core.security.audit.)
- myrm_agent_harness.agent.security.engine::evaluate_tool_call (POS: Layers 1–5 of the security architecture. Pure deterministic evaluation — no side effects, no I/O, trivially testable.)
- myrm_agent_harness.agent.security.guards.untrusted_ingress_fence::is_tool_allowed_under_untrusted_ingress / is_untrusted_ingress_active (POS: Layer 2 runtime security guard. Sits between Inbound Task Ingress and Agent Tool Registry.)
- myrm_agent_harness.agent.security.tool_registry::resolve_permission_type (POS: Tool safety registry — re-exported from core.security.tool_registry.)
- myrm_agent_harness.agent.security.types::PermissionAction / SecurityConfig (POS: Security type definitions — re-exported from core.security.types.)
- myrm_agent_harness.core.security.readonly_research_sandbox::get_readonly_research_sandbox_facade (POS: Entry of the read-only research lease package.)
- myrm_agent_harness.agent.middlewares.approval.batch_processor.social_gate::social_irreversible (POS: union predicate over the call and its PTC script tools)
- myrm_agent_harness.core.security.spend_governance::compute_action_digest / parse_spend_amount (POS: Foundational Agent Commerce governance module in core/security/.)
- myrm_agent_harness.agent.middlewares.approval.script_reading::read_script / is_spending_call (POS: the script a bash call runs, as the approval stages read it)
- myrm_agent_harness.agent.middlewares.approval.script_paths::script_path_denial (POS: what the path policy says about the paths a script's calls name as literals)
- myrm_agent_harness.agent.middlewares.approval.script_card::script_card_context (POS: the card fields of a script, built once for every stage that holds one)
- myrm_agent_harness.toolkits.code_execution.security.ast_parser::is_destructive_shell_tool_call (POS: Shell execution security: AST semantic parsing and capability boundary gating.)
- myrm_agent_harness.toolkits.computer_use.keys::operator_rejection (POS: the platform-free refusal of a lone printable operator as a key name; imported inside the function, the desktop toolkit is heavy)
- myrm_agent_harness.agent.middlewares.approval.denial_diagnostic_bridge::build_auto_review_denial_message (POS: Gives the model something to act on instead of a bare refusal. Used by batch_processor to word the refusals of the read-only lease, the permission engine, the shell-escalation check and the LLM security review.)
- myrm_agent_harness.agent.middlewares.approval.batch_processor._workspace_snapshot::pre_destructive_snapshot_id (POS: 破坏性命令等待审批时的回滚点；决策循环与 YOLO 分支共用。)

[OUTPUT]
- operator_as_key_deny_message: Fail-closed before HITL: lone printable operators are never key names.
- _evaluate_yolo_batch: one verdict per call of a watched run: approved, refused, or pending for the four kinds only a person may accept

[POS]
batch_processor 的 YOLO 分支；由 core 在确认 YOLO 可用、且不是定时运行时调用。
定时运行里没有人能为 YOLO 负责，一律按任务声明的能力结算。YOLO 之下，资金、社交不可逆、破坏性、受保护写入
（指令文件、git 钩子与配置）四类调用仍交给人审批。
"""

from __future__ import annotations

import logging

from langchain_core.messages import ToolCall

from myrm_agent_harness.agent.middlewares.approval.batch_processor.social_gate import social_irreversible
from myrm_agent_harness.agent.security.approval_reason import is_human_only
from myrm_agent_harness.agent.security.audit import record_decision
from myrm_agent_harness.agent.security.engine import (
    evaluate_tool_call,
)
from myrm_agent_harness.agent.security.guards.untrusted_ingress_fence import (
    is_tool_allowed_under_untrusted_ingress,
    is_untrusted_ingress_active,
)
from myrm_agent_harness.agent.security.tool_registry import (
    resolve_permission_type,
)
from myrm_agent_harness.agent.security.types import (
    PermissionAction,
    SecurityConfig,
)
from myrm_agent_harness.core.security.readonly_research_sandbox import get_readonly_research_sandbox_facade
from myrm_agent_harness.core.security.spend_governance import (
    compute_action_digest,
    parse_spend_amount,
)
from myrm_agent_harness.toolkits.code_execution.security.ast_parser import (
    is_destructive_shell_tool_call,
)

from ..denial_diagnostic_bridge import build_auto_review_denial_message
from ..script_card import script_card_context
from ..script_paths import script_path_denial
from ..script_reading import is_spending_call, read_script
from ._workspace_snapshot import pre_destructive_snapshot_id

_VISION_KEY_TOOL_NAMES = frozenset({"desktop_vision_tool", "desktop_vision"})


def operator_as_key_deny_message(tool_name: str, tool_input: dict[str, object]) -> str | None:
    """Fail-closed before HITL: lone printable operators are never key names.

    The refusal is the one ``desktop_vision_action`` returns at runtime (``keys.operator_rejection``), so the model
    receives the same remediation without an approval card or display I/O.
    """
    if tool_name not in _VISION_KEY_TOOL_NAMES:
        return None
    if str(tool_input.get("action", "") or "").strip().lower() != "key":
        return None
    text = tool_input.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    from myrm_agent_harness.toolkits.computer_use.keys import operator_rejection

    rejection = operator_rejection(text)
    return None if rejection is None else rejection.reply()


logger = logging.getLogger(__name__)


async def _evaluate_yolo_batch(
    tool_calls: list[ToolCall],
    config: SecurityConfig,
    *,
    workspace_root: str | None,
    session_key: str,
) -> tuple[
    list[tuple[int, ToolCall]],
    list[tuple[int, ToolCall, str]],
    list[tuple[int, ToolCall, str, str, dict[str, object] | None]],
]:
    auto_approved: list[tuple[int, ToolCall]] = []
    auto_denied: list[tuple[int, ToolCall, str]] = []
    pending_approval: list[tuple[int, ToolCall, str, str, dict[str, object] | None]] = []

    suffix = "" if not config.yolo_mode_timeout else f" (expires in {config.yolo_mode_timeout}s)"
    logger.info(
        "[YOLO] Auto-approving tool calls%s (session: %s)",
        suffix,
        session_key,
    )
    for idx, tool_call in enumerate(tool_calls):
        tool_name = tool_call.get("name", "unknown")
        tool_input: dict[str, object] = tool_call.get("args", {})
        operator_deny = operator_as_key_deny_message(tool_name, tool_input)
        if operator_deny is not None:
            logger.warning(
                "[OPERATOR_AS_KEY] Auto-deny %s before YOLO/HITL (session: %s)",
                tool_name,
                session_key,
            )
            record_decision(
                tool_name,
                "OPERATOR_AS_KEY_DENY",
                "Lone printable operator rejected as vision key name",
                tool_call_id=tool_call.get("id") or "",
            )
            auto_denied.append((idx, tool_call, operator_deny))
            continue
        if is_untrusted_ingress_active() and not is_tool_allowed_under_untrusted_ingress(tool_name):
            logger.warning(
                "[INGRESS_FENCE] Tool %s DENIED under untrusted ingress (YOLO overridden)",
                tool_name,
            )
            record_decision(
                tool_name,
                "INGRESS_FENCE_YOLO_BLOCKED",
                f"Tool '{tool_name}' stripped under untrusted ingress",
                tool_call_id=tool_call.get("id") or "",
            )
            auto_denied.append(
                (
                    idx,
                    tool_call,
                    f"Untrusted ingress fence: tool '{tool_name}' stripped for external tasks",
                )
            )
            continue

        ro_allowed, ro_reason = get_readonly_research_sandbox_facade().evaluate_tool(session_key, tool_name)
        if not ro_allowed:
            logger.warning(
                "[READONLY_RESEARCH_LEASE] Tool %s DENIED under YOLO (session: %s): %s",
                tool_name,
                session_key,
                ro_reason,
            )
            record_decision(
                tool_name, "READONLY_RESEARCH_LEASE_BLOCKED", ro_reason, tool_call_id=tool_call.get("id") or ""
            )
            auto_denied.append((idx, tool_call, build_auto_review_denial_message(tool_name, ro_reason)))
            continue

        permission_type = resolve_permission_type(tool_name, tool_input)
        action, reason = evaluate_tool_call(
            permission_type,
            tool_input,
            config,
            workspace_root=workspace_root,
            tool_name=tool_name,
        )
        script = read_script(tool_name, tool_input)
        if script is not None and action != PermissionAction.DENY:
            denial = script_path_denial(script, config.path_policy, workspace_root)
            if denial is not None:
                action, reason = PermissionAction.DENY, f"PTC {denial}"
        if action == PermissionAction.DENY:
            logger.warning(
                "[YOLO] Tool %s DENIED despite YOLO mode: %s (session: %s)",
                tool_name,
                reason,
                session_key,
            )
            record_decision(tool_name, "YOLO_DENY_OVERRIDE", reason, tool_call_id=tool_call.get("id") or "")
            auto_denied.append((idx, tool_call, build_auto_review_denial_message(tool_name, reason)))
        elif is_spending_call(tool_name, tool_input, script):
            logger.warning(
                "[YOLO_FINANCIAL_GATE] Tool %s blocked from YOLO auto-approval (financial spend detected)",
                tool_name,
            )
            record_decision(
                tool_name,
                "YOLO_FINANCIAL_GATE_BLOCKED",
                "Financial spend tools are immune to YOLO auto-approval",
                tool_call_id=tool_call.get("id") or "",
            )
            paid = script.spend_arguments if script is not None and script.spends else tool_input
            spend_amt, spend_cur = parse_spend_amount(paid)
            spend_digest = compute_action_digest(tool_name, tool_input)
            spend_ctx: dict[str, object] = {
                "is_spend": True,
                "spend_amount": spend_amt,
                "spend_currency": spend_cur,
                "action_digest": spend_digest,
                "high_risk": True,
                "hide_allow_always": True,
                **({} if script is None else script_card_context(script)),
            }
            disp_amt = f"{spend_amt:.2f} {spend_cur}" if spend_amt is not None else "transaction"
            pending_approval.append(
                (
                    idx,
                    tool_call,
                    permission_type,
                    f"Financial spend operation requires explicit approval ({disp_amt})",
                    spend_ctx,
                )
            )
        elif social_irreversible(script, tool_name, tool_input):
            logger.warning(
                "[YOLO_SOCIAL_IRREVERSIBLE_GATE] Tool %s blocked from YOLO auto-approval (socially irreversible)",
                tool_name,
            )
            record_decision(
                tool_name,
                "YOLO_SOCIAL_IRREVERSIBLE_BLOCKED",
                "Socially irreversible operations are immune to YOLO auto-approval",
                tool_call_id=tool_call.get("id") or "",
            )
            irreversible_ctx: dict[str, object] = {
                "socially_irreversible": True,
                "high_risk": True,
                "hide_allow_always": True,
            }
            pending_approval.append(
                (
                    idx,
                    tool_call,
                    permission_type,
                    f"Socially irreversible operation ({tool_name}) requires explicit human approval",
                    irreversible_ctx,
                )
            )
        else:
            is_destr, destr_reason, blast_info = is_destructive_shell_tool_call(tool_name, tool_input)
            if is_destr:
                logger.warning(
                    "[YOLO_DESTRUCTIVE_IRREVERSIBLE_GATE] Tool %s blocked from YOLO auto-approval (%s)",
                    tool_name,
                    destr_reason,
                )
                record_decision(
                    tool_name,
                    "YOLO_DESTRUCTIVE_IRREVERSIBLE_BLOCKED",
                    f"Irreversible destructive operations are immune to YOLO auto-approval: {destr_reason}",
                    tool_call_id=tool_call.get("id") or "",
                )
                destr_ctx: dict[str, object] = {
                    "irreversible_destructive": True,
                    "high_risk": True,
                    "hide_allow_always": True,
                    "blast_radius": blast_info,
                    "snapshot_id": pre_destructive_snapshot_id(),
                }
                pending_approval.append(
                    (
                        idx,
                        tool_call,
                        permission_type,
                        f"Irreversible destructive operation ({destr_reason or tool_name}) requires explicit human approval",
                        destr_ctx,
                    )
                )
            elif is_human_only(reason):
                logger.warning(
                    "[YOLO_PROTECTED_WRITE_GATE] Tool %s blocked from YOLO auto-approval: %s",
                    tool_name,
                    reason,
                )
                record_decision(
                    tool_name, "YOLO_PROTECTED_WRITE_BLOCKED", reason, tool_call_id=tool_call.get("id") or ""
                )
                # The engine's own reason goes on: the card words it by its code, as it does without YOLO.
                pending_approval.append(
                    (idx, tool_call, permission_type, reason, {"high_risk": True, "hide_allow_always": True})
                )
            else:
                record_decision(
                    tool_name, "YOLO_AUTO_APPROVE", "YOLO mode enabled", tool_call_id=tool_call.get("id") or ""
                )
                auto_approved.append((idx, tool_call))
    return auto_approved, auto_denied, pending_approval
