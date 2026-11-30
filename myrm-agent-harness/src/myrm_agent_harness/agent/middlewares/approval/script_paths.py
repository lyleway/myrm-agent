"""What the path policy says about the paths a script's calls name as literals.

[INPUT]
- script_reading::ScriptReading (POS: the script a bash call runs, as the approval stages read it)
- agent.security.path_floor::path_floor_refusal / MCP_EXTRA_PATH_KEYS (POS: the verdict on every path a call's parameters name, run by the IPC server for each request)
- agent.security.checks::check_path_policy (POS: the path-zone verdict of the permission engine)
- agent.security.approval_reason::is_human_only (POS: which asks only a person may answer)
- core.security.tool_registry.file_args::host_file_paths (POS: the host files a tool call names)

[OUTPUT]
- script_path_denial: the refusal for a script whose call names a path the server's floor refuses.
- script_path_ask: the ask for a script whose call names a path outside the run's zones.

[POS]
The static half of the path floor for a script. The IPC server judges every call the script makes, with the arguments it
really sends; the approval stages see only the arguments written as literals, so a verdict here is a preview that spares
a person a card the server would refuse after the fact, and never a replacement for the server's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.middlewares.approval.script_reading import ScriptReading
    from myrm_agent_harness.agent.security.approval_reason import CodedReason
    from myrm_agent_harness.core.security.types import PathPolicy


def script_path_denial(script: ScriptReading, policy: PathPolicy, workspace_root: str | None) -> str | None:
    """The text a script is refused with when one of its calls names a path the server's floor refuses, else ``None``.

    An ask only a person may answer is refused too: the script has no way to carry the answer to its server, whose
    floor refuses these whatever a person says.
    """
    from myrm_agent_harness.agent.security.path_floor import HUMAN_ONLY_MESSAGE, path_floor_refusal

    for _tool, arguments in script.sites:
        refusal = path_floor_refusal(arguments, policy, workspace_root)
        if refusal is not None:
            return HUMAN_ONLY_MESSAGE if refusal.ask is not None else refusal.message
    return None


def script_path_ask(script: ScriptReading, policy: PathPolicy, workspace_root: str) -> str | CodedReason | None:
    """The reason of the first ask the path policy puts to a path a call names, written as a write; else ``None``."""
    from myrm_agent_harness.agent.security.checks import check_path_policy
    from myrm_agent_harness.agent.security.path_floor import MCP_EXTRA_PATH_KEYS
    from myrm_agent_harness.agent.security.types import PermissionAction
    from myrm_agent_harness.core.security.tool_registry.file_args import host_file_paths

    for _tool, arguments in script.sites:
        for path in host_file_paths(arguments, extra_keys=MCP_EXTRA_PATH_KEYS):
            action, reason = check_path_policy(path, policy, workspace_root, require_write=True)
            if action is PermissionAction.ASK:
                return reason
    return None
