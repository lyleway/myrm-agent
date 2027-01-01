"""Security enforcement middleware — boundary rules and multi-layer defense.

[INPUT]
- agent.security.detection.content_boundary (boundary tags)
- agent.security.detection.leak_detector / prompt_guard / pii (defense layers)
- agent.middlewares._session_context (canary, privacy policy, terminal errors)

[OUTPUT]
- SecurityBoundaryMiddleware: SECURITY_BOUNDARY_SYSTEM_RULES injection
- CanaryMiddleware: session canary instruction, behind the user's input
- SecurityGuardrailMiddleware: eight-layer defense middleware
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from myrm_agent_harness.agent.middlewares.security.canary_middleware import CanaryMiddleware
    from myrm_agent_harness.agent.middlewares.security.security_boundary_middleware import SecurityBoundaryMiddleware
    from myrm_agent_harness.agent.middlewares.security.security_guardrail_middleware import SecurityGuardrailMiddleware

_EXPORTS: dict[str, tuple[str, str]] = {
    "CanaryMiddleware": ("myrm_agent_harness.agent.middlewares.security.canary_middleware", "CanaryMiddleware"),
    "SecurityBoundaryMiddleware": ("myrm_agent_harness.agent.middlewares.security.security_boundary_middleware", "SecurityBoundaryMiddleware"),
    "SecurityGuardrailMiddleware": ("myrm_agent_harness.agent.middlewares.security.security_guardrail_middleware", "SecurityGuardrailMiddleware"),
}

__all__ = [
    "CanaryMiddleware",
    "SecurityBoundaryMiddleware",
    "SecurityGuardrailMiddleware",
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
