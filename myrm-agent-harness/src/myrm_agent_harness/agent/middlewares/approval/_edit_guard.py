"""The shell edits an approval may not carry through.

[INPUT]
- toolkits.code_execution.security.command_explainer.extract::extract_shell_command_text / is_shell_approval_tool (POS: the command text of a shell approval call)
- toolkits.code_execution.security.risk_classifier::CommandRiskLevel / classify_command_risk (POS: how risky a command line reads)

[OUTPUT]
- edited_shell_edit_block_reason: the rejection reason when an edited shell command must be approved again.

[POS]
A person who edits a command on an approval card answered the old command's risk, not the new one's: an edit that makes
a shell command more than safe goes back to the agent for a new approval. ``_batch_decisions`` asks before it applies
an edit.
"""

from __future__ import annotations

_EDIT_REAPPROVAL_MESSAGE = (
    "Edited command requires new approval: modified shell commands with "
    "non-safe risk must be re-submitted by the agent."
)

_SHELL_EDIT_PERMISSION_TYPES = frozenset({"shell_exec", "code_interpreter"})


def edited_shell_edit_block_reason(
    tool_name: str,
    permission_type: str,
    original_args: dict[str, object],
    edited_args: dict[str, object],
) -> str | None:
    """Return a rejection reason when an edited shell command must be re-approved."""
    from myrm_agent_harness.toolkits.code_execution.security.command_explainer.extract import (
        extract_shell_command_text,
        is_shell_approval_tool,
    )
    from myrm_agent_harness.toolkits.code_execution.security.risk_classifier import (
        CommandRiskLevel,
        classify_command_risk,
    )

    if permission_type not in _SHELL_EDIT_PERMISSION_TYPES:
        return None
    if not is_shell_approval_tool(tool_name):
        return None

    original_cmd = extract_shell_command_text(original_args)
    edited_cmd = extract_shell_command_text(edited_args)
    if not edited_cmd or original_cmd.strip() == edited_cmd.strip():
        return None
    if classify_command_risk(edited_cmd) == CommandRiskLevel.SAFE:
        return None
    return _EDIT_REAPPROVAL_MESSAGE
