"""Intent envelope and boundary guard for computer use toolkit.

[INPUT]
- (none)

[OUTPUT]
- IntentEnvelopeSpec, WindowHierarchyContext, EnvelopeCheckResult, check_envelope_action

[POS]
Generic, framework-agnostic intent envelope contracts and the app-boundary and step-budget check for scoped,
non-interruptive desktop action execution. Key combinations and typed text are judged by keys/ and safety.py, not here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

_SYSTEM_DIALOG_BUNDLE_IDS: frozenset[str] = frozenset(
    {
        "com.apple.appkit.xpc.openandsavepanelservice",
        "com.apple.finder",
        "com.apple.securityui",
        "com.apple.coreauthui",
    }
)


@dataclass(frozen=True)
class WindowHierarchyContext:
    """Window context representing active application and window hierarchy."""

    app_name: str = ""
    app_id: str = ""
    window_title: str = ""
    parent_app_id: str | None = None
    is_system_dialog: bool = False

    def is_system_modal(self) -> bool:
        """Return True if this window is a known system sheet or picker."""
        if self.is_system_dialog:
            return True
        norm_id = self.app_id.strip().lower()
        return norm_id in _SYSTEM_DIALOG_BUNDLE_IDS or "openandsave" in norm_id


@dataclass
class IntentEnvelopeSpec:
    """Execution boundary envelope declared for a scoped task."""

    task_id: str
    allowed_app_names: tuple[str, ...] = ()
    allowed_app_ids: tuple[str, ...] = ()
    max_actions: int = 30
    used_actions: int = 0
    idle_timeout_seconds: float = 180.0
    allow_system_dialogs: bool = True

    def is_budget_exhausted(self) -> bool:
        """Return True if the action budget has been fully consumed."""
        return self.used_actions >= self.max_actions

    def remaining_budget(self) -> int:
        """Return remaining action count."""
        return max(0, self.max_actions - self.used_actions)


@dataclass(frozen=True)
class EnvelopeCheckResult:
    """Result of checking an action against the active intent envelope."""

    allowed: bool
    reason: Literal[
        "ok",
        "out_of_boundary",
        "budget_exhausted",
        "system_dialog_parent_untrusted",
        "idle_timeout",
    ]
    detail: str = ""


def check_envelope_action(
    *,
    envelope: IntentEnvelopeSpec,
    window: WindowHierarchyContext,
) -> EnvelopeCheckResult:
    """Evaluate whether an action is permitted within the given envelope."""
    if envelope.is_budget_exhausted():
        return EnvelopeCheckResult(
            allowed=False,
            reason="budget_exhausted",
            detail=f"Budget exhausted ({envelope.used_actions}/{envelope.max_actions})",
        )

    norm_target_id = window.app_id.strip().lower()
    norm_target_name = window.app_name.strip().lower()

    allowed_ids = {item.strip().lower() for item in envelope.allowed_app_ids if item.strip()}
    allowed_names = {item.strip().lower() for item in envelope.allowed_app_names if item.strip()}

    if window.is_system_modal() and envelope.allow_system_dialogs:
        if window.parent_app_id:
            norm_parent = window.parent_app_id.strip().lower()
            if norm_parent in allowed_ids or any(name in norm_parent for name in allowed_names):
                return EnvelopeCheckResult(allowed=True, reason="ok")
            return EnvelopeCheckResult(
                allowed=False,
                reason="system_dialog_parent_untrusted",
                detail=f"System dialog parent {window.parent_app_id} is untrusted",
            )
        return EnvelopeCheckResult(allowed=True, reason="ok")

    if norm_target_id and norm_target_id in allowed_ids:
        return EnvelopeCheckResult(allowed=True, reason="ok")

    if norm_target_name:
        if norm_target_name in allowed_names:
            return EnvelopeCheckResult(allowed=True, reason="ok")
        for target in allowed_names:
            if len(target) >= 3:
                pattern = rf"\b{re.escape(target)}\b"
                if re.search(pattern, norm_target_name):
                    return EnvelopeCheckResult(allowed=True, reason="ok")

    return EnvelopeCheckResult(
        allowed=False,
        reason="out_of_boundary",
        detail=f"App {window.app_name} ({window.app_id}) is outside envelope",
    )
