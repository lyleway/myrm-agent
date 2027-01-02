"""Completion guard: the finish gate that holds an answer back until the run has earned it.

[INPUT]
- .guard::CompletionGuard, reset_completion_guard (POS: the after_model gate)
- .checklist::build_checklist (POS: task-aware verification checklist)
- .verification::classify_verification (POS: which bash command counts as verification)
- .safety::is_mutating_tool (POS: effectful tool detection)
- .state::attach_disclosure_to_event (POS: per-turn disclosure payload for the message_end event)

[OUTPUT]
- CompletionGuard, reset_completion_guard, build_checklist, classify_verification, is_mutating_tool, attach_disclosure_to_event

[POS]
Public surface of the completion guard package. The modules a caller outside the package needs besides these
(``capabilities``, ``directive_middleware``, ``state``) are imported by their own path.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.middlewares.completion.completion_guard.checklist import build_checklist
    from myrm_agent_harness.agent.middlewares.completion.completion_guard.guard import (
        CompletionGuard,
        reset_completion_guard,
    )
    from myrm_agent_harness.agent.middlewares.completion.completion_guard.safety import is_mutating_tool
    from myrm_agent_harness.agent.middlewares.completion.completion_guard.state import attach_disclosure_to_event
    from myrm_agent_harness.agent.middlewares.completion.completion_guard.verification import classify_verification

_EXPORTS: dict[str, tuple[str, str]] = {
    "CompletionGuard": ("myrm_agent_harness.agent.middlewares.completion.completion_guard.guard", "CompletionGuard"),
    "attach_disclosure_to_event": ("myrm_agent_harness.agent.middlewares.completion.completion_guard.state", "attach_disclosure_to_event"),
    "build_checklist": ("myrm_agent_harness.agent.middlewares.completion.completion_guard.checklist", "build_checklist"),
    "classify_verification": ("myrm_agent_harness.agent.middlewares.completion.completion_guard.verification", "classify_verification"),
    "is_mutating_tool": ("myrm_agent_harness.agent.middlewares.completion.completion_guard.safety", "is_mutating_tool"),
    "reset_completion_guard": ("myrm_agent_harness.agent.middlewares.completion.completion_guard.guard", "reset_completion_guard"),
}

__all__ = [
    "CompletionGuard",
    "attach_disclosure_to_event",
    "build_checklist",
    "classify_verification",
    "is_mutating_tool",
    "reset_completion_guard",
]


def __getattr__(name: str) -> object:
    try:
        module_name, attr_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc

    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(__all__ + [name for name in globals() if not name.startswith("_")]))
