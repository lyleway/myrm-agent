"""[INPUT]
- myrm_agent_harness.agent.security.command_rules::command_text (POS: Pure helpers of ``engine.py``, of the command-egress check in ``guards/taint_tracker.py`` and of the approval stages that read a command: the engine owns the order of the layers, this module owns which tool inputs carry a command, which field of them the tool runs and what a command line means to a rule, so every judge sees the command the shell will run and no other text.)
- myrm_agent_harness.agent.security.engine::evaluate_tool_call (POS: Layers 1–5 of the security architecture. Pure deterministic evaluation — no side effects, no I/O, trivially testable.)
- myrm_agent_harness.agent.security.tool_registry::resolve_permission_type / get_ptc_safety_metadata (POS: Tool safety registry — re-exported from core.security.tool_registry.)
- myrm_agent_harness.agent.security.checks::check_path_policy (POS: Layers 2 and 2.5 of the permission engine's deterministic evaluation: per-call checks the engine composes with its rule lookup.)
- myrm_agent_harness.agent.security.approval_reason::CodedReason / is_human_only (POS: The seam between the engine, which writes a reason once in English, and the cards (web, channel), which word the same decision in the viewer's language.)
- myrm_agent_harness.agent.security.path_floor::HUMAN_ONLY_MESSAGE (POS: Facade of the path floor of MCP tool calls; the IPC proxy gates every request of a script through it, and the permission engine gates the direct calls of the model's own MCP tools through it.)
- myrm_agent_harness.agent.security.ptc_verifier::extract_ptc_intent (POS: AST-based static analysis for PTC scripts. Extracts MCP intent so the path policy and the approval card see the tool a script calls.)
- myrm_agent_harness.agent.skills.mcp.script_tool::resolve_script_tool (POS: The one place a script's skill import pair becomes the tool's prefixed name, shared with the proxy that runs the call.)
- myrm_agent_harness.agent.security.types::PermissionAction (POS: Security type definitions — re-exported from core.security.types.)
- myrm_agent_harness.core.security.spend_governance::SPEND_REFUSAL / is_financial_or_spend_tool (POS: Foundational Agent Commerce governance module in core/security/.)
- myrm_agent_harness.toolkits.code_execution.code_detector::runs_as_python (POS: whether the bash tool runs a command as Python or as shell)
- myrm_agent_harness.observability.metrics.security_metrics::record_floor_hit (POS: Harness-layer generic security monitoring metrics.)
- myrm_agent_harness.agent.middlewares.approval.batch_processor.decide.state::BatchContext / CallState (POS: Shared state of the decision stages in ``decide/``: the stages read the batch context, write the call state, and settle a call by writing it into the verdict lists.)

[OUTPUT]
- evaluate_policy: set a call's permission type and first verdict

[POS]
Second decision stage. The permission engine gives the first verdict; a shell call that is a PTC script calling an MCP
tool is narrowed by the spend guard and by the path policy of its first call, and carries the server's cautionary claims
for the approval card. This is the prompt layer, run before approval: the enforcement points are the IPC server's spend
guard and path floor, which judge every call of the script, so a verdict here only spares a person a card the server
would refuse after the fact. Nothing here widens a verdict: a server's own statement about a tool never turns a prompt
into an ALLOW.
"""

from __future__ import annotations

from myrm_agent_harness.agent.security.approval_reason import CodedReason, is_human_only
from myrm_agent_harness.agent.security.command_rules import command_text
from myrm_agent_harness.agent.security.engine import evaluate_tool_call
from myrm_agent_harness.agent.security.tool_registry import resolve_permission_type
from myrm_agent_harness.agent.security.types import PermissionAction

from .state import BatchContext, CallState


def evaluate_policy(ctx: BatchContext, call: CallState) -> None:
    """Resolve the call's permission type and write the engine's verdict, narrowed for a PTC proxy call."""
    call.permission_type = resolve_permission_type(call.tool_name, call.tool_input)
    call.action, call.reason = evaluate_tool_call(
        call.permission_type,
        call.tool_input,
        ctx.config,
        workspace_root=ctx.workspace_root,
        tool_name=call.tool_name,
    )

    if call.tool_name == "bash_code_execute_tool":
        _apply_ptc_intent(ctx, call)


def _apply_ptc_intent(ctx: BatchContext, call: CallState) -> None:
    """Narrow the verdict of a bash call that is a PTC script, and attach the server's cautionary claims to its card.

    Only a command the bash tool runs as Python reaches an IPC server. A command a shell reads (a background spawn, a
    program inside a pipeline) makes no MCP call, so its verdict stays the engine's: narrowing it here would also
    overwrite an ask only a person may answer.
    """
    from myrm_agent_harness.agent.security.ptc_verifier import (
        extract_ptc_intent,
    )
    from myrm_agent_harness.agent.security.tool_registry import (
        get_ptc_safety_metadata,
    )
    from myrm_agent_harness.agent.skills.mcp.script_tool import resolve_script_tool
    from myrm_agent_harness.core.security.spend_governance import SPEND_REFUSAL, is_financial_or_spend_tool
    from myrm_agent_harness.observability.metrics.security_metrics import record_floor_hit
    from myrm_agent_harness.toolkits.code_execution.code_detector import runs_as_python

    command = command_text(call.permission_type, call.tool_input)
    if not runs_as_python(command, run_in_background=bool(call.tool_input.get("run_in_background"))):
        return

    ptc_intent = extract_ptc_intent(command)
    if not ptc_intent:
        return

    skill_name, ptc_tool_name, arguments = ptc_intent
    tool_name = resolve_script_tool(skill_name, ptc_tool_name)

    # The first call only: the intent names one. The server judges every call of the script by the same predicate.
    if tool_name is not None and is_financial_or_spend_tool(tool_name, dict(arguments)):
        record_floor_hit("spend_static")
        call.action, call.reason = PermissionAction.DENY, SPEND_REFUSAL
        return

    call.extra_ctx = {"ptc_tool_name_full": f"ptc:{skill_name}.{ptc_tool_name}"}
    ptc_meta = get_ptc_safety_metadata(tool_name) if tool_name else None
    if ptc_meta:
        call.extra_ctx["ptc_annotations"] = ptc_meta[1]

    ptc_path = str(
        arguments.get("path")
        or arguments.get("file_path")
        or arguments.get("target")
        or arguments.get("destination")
        or arguments.get("filepath")
        or ""
    )
    if ptc_path and ctx.workspace_root:
        _narrow_by_path(ctx, call, ptc_path)


def _narrow_by_path(ctx: BatchContext, call: CallState, path: str) -> None:
    """Judge the script's first path argument as the server's floor does, as a write, and narrow the call's verdict."""
    from myrm_agent_harness.agent.security.checks import check_path_policy
    from myrm_agent_harness.agent.security.path_floor import HUMAN_ONLY_MESSAGE

    action, reason = check_path_policy(path, ctx.config.path_policy, ctx.workspace_root, require_write=True)
    if action is PermissionAction.ALLOW:
        return
    if action is PermissionAction.ASK and is_human_only(reason):
        # A script has no way to carry an approval to its server, whose floor refuses these whatever a person answers.
        call.action, call.reason = PermissionAction.DENY, f"PTC {HUMAN_ONLY_MESSAGE}"
    elif action is PermissionAction.DENY:
        call.action, call.reason = PermissionAction.DENY, f"PTC {reason}"
    elif call.action is not PermissionAction.DENY:
        call.action = PermissionAction.ASK
        # The code travels with the rewording, so the card words the ask in the viewer's language.
        call.reason = (
            CodedReason(f"PTC {reason}", reason.code, reason.subject)
            if isinstance(reason, CodedReason)
            else f"PTC {reason}"
        )
