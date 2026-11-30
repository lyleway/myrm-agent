"""Execution interceptor protocol and the hooks that report actions to it.

[INPUT]
- .security.external_effect_detector::detect_external_effects (POS: external-effect classifier for shell commands)

[OUTPUT]
- ActionPayload: what an interceptor is told about an action
- ExecutionInterceptor: protocol a host implements to react before an action that can change the workspace or reach outside it
- set_execution_interceptor / get_execution_interceptor: process-wide interceptor slot
- trigger_action_hook: timeout-guarded interceptor call
- trigger_bash_action_hook: reports a shell command the agent issued, with the external effects it reaches for

[POS]
Seam between the code-execution toolkit and a host that wants to snapshot or audit actions. Every route that runs
something the agent wrote (shell command, background command, Python code, file write or delete) reports itself before it
runs; the host decides what each report calls for, because a command line does not tell whether it changes files.
"""

import asyncio
import logging
from typing import Protocol, TypedDict

from myrm_agent_harness.toolkits.code_execution.security.external_effect_detector import detect_external_effects

logger = logging.getLogger(__name__)


class ActionPayload(TypedDict, total=False):
    """What an interceptor is told about an action.

    Every action carries ``session_id`` (None outside an agent turn). A native file operation also carries ``path``;
    a shell command carries ``command`` (the text the agent issued, not the script the shell runs) and
    ``external_effects`` (effect categories from ``detect_external_effects``; empty when none).
    """

    path: str
    session_id: str | None
    command: str
    external_effects: list[str]


class ExecutionInterceptor(Protocol):
    """Protocol for intercepting code execution actions."""

    async def before_action(self, workspace_path: str, action_type: str, payload: ActionPayload) -> None:
        """Called before an action that can change the workspace or reach outside it.

        That is a file write or delete, a shell command (foreground or background), or a Python run; the
        interceptor sees every one of them and judges which need a restore point or a record.

        Args:
            workspace_path: The root path of the workspace.
            action_type: The type of action ('bash', 'python', 'file_write', 'file_delete').
            payload: The details of the action.
        """
        ...


_interceptor: ExecutionInterceptor | None = None


def set_execution_interceptor(interceptor: ExecutionInterceptor | None) -> None:
    """Set the global execution interceptor."""
    global _interceptor
    _interceptor = interceptor


def get_execution_interceptor() -> ExecutionInterceptor | None:
    """Get the global execution interceptor."""
    return _interceptor


async def trigger_action_hook(workspace_path: str, action_type: str, payload: ActionPayload) -> None:
    """Safely trigger the interceptor with a timeout, ensuring it never blocks execution."""
    interceptor = get_execution_interceptor()
    if not interceptor:
        return

    try:
        # 3 second timeout to ensure we never block the main execution flow
        await asyncio.wait_for(interceptor.before_action(workspace_path, action_type, payload), timeout=3.0)
    except TimeoutError:
        logger.warning(f"ExecutionInterceptor timeout after 3.0s for {action_type}")
    except Exception as e:
        logger.warning(f"ExecutionInterceptor failed for {action_type}: {e}")


async def trigger_bash_action_hook(workspace_path: str, command: str, session_id: str | None) -> None:
    """Report a shell command the agent issued, with the external effects it reaches for."""
    await trigger_action_hook(
        workspace_path=workspace_path,
        action_type="bash",
        payload={
            "command": command,
            "session_id": session_id,
            "external_effects": detect_external_effects(command),
        },
    )
