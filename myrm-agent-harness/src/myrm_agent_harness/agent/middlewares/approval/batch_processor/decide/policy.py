"""[INPUT]
- myrm_agent_harness.agent.security.approval_reason::CodedReason (POS: The seam between the engine, which writes a reason once in English, and the cards (web, channel), which word the same decision in the viewer's language.)
- myrm_agent_harness.agent.security.engine::evaluate_tool_call (POS: Layers 1–5 of the security architecture. Pure deterministic evaluation — no side effects, no I/O, trivially testable.)
- myrm_agent_harness.agent.security.tool_registry::resolve_permission_type (POS: Tool safety registry — re-exported from core.security.tool_registry.)
- myrm_agent_harness.agent.security.types::PermissionAction (POS: Security type definitions — re-exported from core.security.types.)
- myrm_agent_harness.agent.middlewares.approval.script_reading::ScriptReading (POS: the script a bash call runs, as the approval stages read it)
- myrm_agent_harness.agent.middlewares.approval.script_card::script_card_context (POS: the card fields of a script, built once for every stage that holds one)
- myrm_agent_harness.agent.middlewares.approval.script_paths::script_path_denial / script_path_ask (POS: what the path policy says about the paths a script's calls name as literals)
- myrm_agent_harness.agent.middlewares.approval.batch_processor.decide.state::BatchContext / CallState (POS: Shared state of the decision stages in ``decide/``: the stages read the batch context, write the call state, and settle a call by writing it into the verdict lists.)

[OUTPUT]
- evaluate_policy: set a call's permission type and first verdict

[POS]
Second decision stage. The permission engine gives the first verdict; a shell call that is a PTC script calling MCP
tools is narrowed by the path policy over the paths its calls name, and carries the tool set it reaches and the
server's cautionary claims for the approval card. This is the prompt layer, run before approval: the enforcement
points are the IPC server's gates, which judge every call the script makes, so a verdict here only spares a person a
card the server would refuse after the fact. Nothing here widens a verdict: a server's own statement about a tool never
turns a prompt into an ALLOW. A payment in the script is not decided here: the later stages keep it from every allow
source and put it to a person.
"""

from __future__ import annotations

from myrm_agent_harness.agent.security.approval_reason import CodedReason
from myrm_agent_harness.agent.security.engine import evaluate_tool_call
from myrm_agent_harness.agent.security.tool_registry import resolve_permission_type
from myrm_agent_harness.agent.security.types import PermissionAction

from ...script_card import script_card_context
from ...script_paths import script_path_ask, script_path_denial
from ...script_reading import ScriptReading
from .state import BatchContext, CallState


def evaluate_policy(ctx: BatchContext, call: CallState) -> None:
    """Resolve the call's permission type and write the engine's verdict, narrowed for a PTC script."""
    call.permission_type = resolve_permission_type(call.tool_name, call.tool_input)
    call.action, call.reason = evaluate_tool_call(
        call.permission_type,
        call.tool_input,
        ctx.config,
        workspace_root=ctx.workspace_root,
        tool_name=call.tool_name,
    )

    if call.script is not None:
        _apply_script(ctx, call, call.script)


def _apply_script(ctx: BatchContext, call: CallState, script: ScriptReading) -> None:
    """Name the tool set on the card and narrow the verdict by the paths the script's calls name."""
    call.context().update(script_card_context(script))

    denial = script_path_denial(script, ctx.config.path_policy, ctx.workspace_root)
    if denial is not None:
        call.action, call.reason = PermissionAction.DENY, f"PTC {denial}"
        return
    if call.action is PermissionAction.DENY or not ctx.workspace_root:
        return
    reason = script_path_ask(script, ctx.config.path_policy, ctx.workspace_root)
    if reason is not None:
        call.action = PermissionAction.ASK
        # The code travels with the rewording, so the card words the ask in the viewer's language.
        call.reason = (
            CodedReason(f"PTC {reason}", reason.code, reason.subject)
            if isinstance(reason, CodedReason)
            else f"PTC {reason}"
        )
