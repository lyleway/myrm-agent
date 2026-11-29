"""Desktop control gate — per-app approval and foreground permission.

[INPUT]
- myrm_agent_harness.toolkits.computer_use.envelope::IntentEnvelopeSpec (POS: 意图包络线结构规范)
- myrm_agent_harness.toolkits.computer_use.types::ForegroundPermissionResult, ForegroundPermissionScope
- myrm_agent_harness.toolkits.computer_use.app_identity::resolve_trust_key, trust_key_matches
- myrm_agent_harness.core.events.types::AgentEventType
- myrm_agent_harness.utils.runtime.progress_sink::get_tool_progress_sink
- app.ai_agents.desktop_control.envelope_manager::DesktopEnvelopeManager (POS: 桌面意图包络线与租约管理器)
- app.ai_agents.desktop_control.registry::DesktopApprovalRegistry, approval_fingerprint, deny_key_for, grant_changed_since, emit_withdraw_card
- app.ai_agents.desktop_control.trust_store::TrustedAppRecord, load_denied_keys, load_trusted_apps_map, save_trusted_apps_map

[OUTPUT]
- DesktopControlGate: async callback for foreground permission requests with envelope fast-path and dynamic escalation

[POS]
Desktop control gate layer. Intercepts foreground actions, verifies execution against intent envelope fast-path, and handles dynamic permission escalation.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import weakref
from pathlib import Path

from myrm_agent_harness.api.security import get_default_screen_detector
from myrm_agent_harness.core.events.types import AgentEventType
from myrm_agent_harness.toolkits.computer_use.app_identity import (
    resolve_trust_key,
    trust_key_matches,
)
from myrm_agent_harness.toolkits.computer_use.envelope import IntentEnvelopeSpec
from myrm_agent_harness.toolkits.computer_use.types import (
    ForegroundPermissionResult,
    ForegroundPermissionScope,
)
from myrm_agent_harness.utils.runtime.progress_sink import get_tool_progress_sink

from app.ai_agents.desktop_control.envelope_manager import DesktopEnvelopeManager
from app.ai_agents.desktop_control.registry import (
    DesktopApprovalRegistry,
    _PendingApproval,
    approval_fingerprint,
    deny_key_for,
    emit_withdraw_card,
    grant_changed_since,
)
from app.ai_agents.desktop_control.trust_store import (
    _APPROVAL_DIR,
    _APPROVAL_FILE,
    TrustedAppRecord,
    load_denied_keys,
    load_trusted_apps_map,
    save_trusted_apps_map,
)

logger = logging.getLogger(__name__)

try:
    _DEFAULT_TIMEOUT_SEC = max(5.0, float(os.getenv("MYRM_DESKTOP_APPROVAL_TIMEOUT_SEC", "60").strip()))
except ValueError:
    _DEFAULT_TIMEOUT_SEC = 60.0
# Last-grant tracker bound; oldest entry sheds first at capacity.
_MAX_GRANTS = 500


def _extract_text_to_type(operation: str) -> str:
    norm_op = operation.strip()
    lower_op = norm_op.lower()
    for prefix in ("type:", "type ", "key:", "key ", "hotkey:", "hotkey "):
        if lower_op.startswith(prefix):
            return norm_op[len(prefix) :].strip()
    if ":" in norm_op and any(k in lower_op for k in ("type", "input", "write", "text", "key", "hotkey")):
        return norm_op.split(":", 1)[1].strip()
    return ""


class DesktopControlGate:
    """Server-side gate implementing ForegroundPermissionCallback for desktop tools."""

    _live_gates: weakref.WeakSet[DesktopControlGate] = weakref.WeakSet()

    def __init__(
        self,
        *,
        workspace_root: str | None,
        auto_grant: bool = False,
        default_timeout_seconds: float = _DEFAULT_TIMEOUT_SEC,
        register_live: bool = True,
        envelope_manager: DesktopEnvelopeManager | None = None,
        task_id: str = "",
    ) -> None:
        self._workspace_root = Path(workspace_root) if workspace_root else None
        self._auto_grant = auto_grant
        self._default_timeout = default_timeout_seconds
        self._task_id = task_id.strip()
        self._envelope_manager = envelope_manager if envelope_manager is not None else DesktopEnvelopeManager()
        self._session_approved_keys: set[str] = set()
        self._always_approved_keys: set[str] = set()
        self._denied_session_keys: set[str] = set()
        self._denied_persistent_keys: set[str] = set()
        self._last_grants: dict[str, tuple[str, float]] = {}
        self._trusted_app_records: dict[str, TrustedAppRecord] = {}
        self._load_persisted_apps()
        root = str(self._workspace_root) if self._workspace_root is not None else None
        self._denied_persistent_keys = load_denied_keys(workspace_root=root)
        if register_live:
            DesktopControlGate._live_gates.add(self)

    @property
    def envelope_manager(self) -> DesktopEnvelopeManager:
        return self._envelope_manager

    def reset_runtime_approval_state(self) -> None:
        """Clear in-memory approval caches and reload persisted always-approved apps.

        Session-final denials reset with the session; operator-configured
        persistent denials survive and reload from disk.
        """
        self._session_approved_keys.clear()
        self._always_approved_keys.clear()
        self._denied_session_keys.clear()
        self._last_grants.clear()
        self._trusted_app_records.clear()
        self._envelope_manager.clear_envelope()
        self._load_persisted_apps()
        root = str(self._workspace_root) if self._workspace_root is not None else None
        self._denied_persistent_keys = load_denied_keys(workspace_root=root)

    @classmethod
    def reset_all_runtime_approval_state(cls) -> None:
        DesktopApprovalRegistry.clear_all()
        for gate in list(cls._live_gates):
            gate.reset_runtime_approval_state()
        try:
            from app.services.agent.gateway import get_agent_gateway

            cleared = get_agent_gateway().reset_all_desktop_session_permission_caches()
            if cleared:
                logger.info(
                    "Reset desktop session permission caches on %s active agent(s)",
                    cleared,
                )
        except Exception as exc:
            logger.warning(
                "Failed to reset active desktop session permission caches: %s",
                exc,
            )

    def _approval_path(self) -> Path | None:
        if self._workspace_root is None:
            return None
        return self._workspace_root / _APPROVAL_DIR / _APPROVAL_FILE

    def _is_denied(self, *, trust_key: str, fingerprint: str) -> bool:
        if trust_key and trust_key in self._denied_persistent_keys:
            return True
        if trust_key and deny_key_for(trust_key=trust_key, fingerprint=fingerprint) in self._denied_session_keys:
            return True
        return False

    def _load_persisted_apps(self) -> None:
        self._trusted_app_records = load_trusted_apps_map(self._approval_path())
        self._always_approved_keys = set(self._trusted_app_records.keys())

    def _is_app_preapproved(self, app_name: str, app_id: str = "") -> bool:
        for stored_key in self._always_approved_keys | self._session_approved_keys:
            if trust_key_matches(stored_key, app_name=app_name, app_id=app_id):
                return True
        return False

    def list_trusted_apps(self) -> list[TrustedAppRecord]:
        return sorted(
            self._trusted_app_records.values(),
            key=lambda item: item["display_name"].lower(),
        )

    def revoke_trusted_app(self, trust_key: str) -> bool:
        normalized = trust_key.strip()
        if not normalized or normalized not in self._trusted_app_records:
            return False

        self._trusted_app_records.pop(normalized, None)
        self._always_approved_keys.discard(normalized)
        self._session_approved_keys.discard(normalized)
        save_trusted_apps_map(self._approval_path(), self._trusted_app_records)
        return True

    def _persist_app(self, app_name: str, app_id: str = "") -> None:
        trust_key = resolve_trust_key(app_name=app_name, app_id=app_id)
        if not trust_key:
            return
        record: TrustedAppRecord = {
            "trust_key": trust_key,
            "display_name": app_name.strip(),
            "app_id": app_id.strip(),
            "scope": ForegroundPermissionScope.always.value,
        }
        self._always_approved_keys.add(trust_key)
        self._trusted_app_records[trust_key] = record
        save_trusted_apps_map(self._approval_path(), self._trusted_app_records)

    async def __call__(
        self,
        *,
        reason: str,
        operation: str,
        estimated_duration_seconds: float,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SEC,
        app_name: str = "",
        window_title: str = "",
        app_id: str = "",
        require_app_approval: bool = True,
        task_id: str = "",
    ) -> ForegroundPermissionResult:
        del estimated_duration_seconds

        effective_task_id = (task_id or self._task_id).strip()
        trust_key = resolve_trust_key(app_name=app_name, app_id=app_id) or ""
        fingerprint = approval_fingerprint(operation=operation, trust_key=trust_key)

        if get_default_screen_detector().is_locked():
            logger.warning(
                "Desktop approval fast-denied: screen is locked (app=%r op=%r fp=%s)",
                app_name,
                operation,
                fingerprint,
            )
            return ForegroundPermissionResult(granted=False)

        if self._auto_grant:
            logger.warning("Desktop approval auto-granted (sandbox, app=%r op=%r fp=%s)", app_name, operation, fingerprint)
            if trust_key:
                self._session_approved_keys.add(trust_key)
            DesktopApprovalRegistry.record_decision(
                request_id="",
                trust_key=trust_key,
                fingerprint=fingerprint,
                operation=operation,
                decision="auto_granted",
                scope=ForegroundPermissionScope.always.value,
            )
            return ForegroundPermissionResult(granted=True, scope=ForegroundPermissionScope.always)

        if require_app_approval and trust_key and self._is_denied(trust_key=trust_key, fingerprint=fingerprint):
            logger.info("Desktop approval denied by rule (app=%r op=%r fp=%s)", app_name, operation, fingerprint)
            DesktopApprovalRegistry.record_decision(
                request_id="",
                trust_key=trust_key,
                fingerprint=fingerprint,
                operation=operation,
                decision="denied_by_rule",
            )
            return ForegroundPermissionResult(granted=False)

        # Non-interruptive Intent Envelope Evaluation
        envelope = self._envelope_manager.get_envelope(effective_task_id or None)
        if require_app_approval and envelope is not None:
            text_to_type = _extract_text_to_type(operation)

            allowed, check_reason, check_detail = self._envelope_manager.evaluate_and_consume(
                app_name=app_name,
                app_id=app_id,
                window_title=window_title,
                text_to_type=text_to_type,
                task_id=effective_task_id or None,
            )
            if allowed:
                if effective_task_id:
                    self._envelope_manager.record_last_operation(effective_task_id, operation)
                asyncio.create_task(self._envelope_manager.emit_progress(effective_task_id or None))
                return ForegroundPermissionResult(
                    granted=True,
                    scope=ForegroundPermissionScope.once,
                )
            # Boundary violation or quota exhausted: escalate to user approval
            reason = f"[{check_reason.upper()}] {check_detail or reason}"

        if require_app_approval and self._is_app_preapproved(app_name, app_id):
            return ForegroundPermissionResult(
                granted=True,
                scope=ForegroundPermissionScope.once,
            )

        sink = get_tool_progress_sink()
        if sink is None:
            return ForegroundPermissionResult(granted=False)

        changed = grant_changed_since(
            self._last_grants.get(trust_key),
            fingerprint=fingerprint,
            now=time.monotonic(),
        )
        request_id, pending = DesktopApprovalRegistry.create(
            reason=reason,
            operation=operation,
            app_name=app_name,
            window_title=window_title,
            app_id=app_id,
            fingerprint=fingerprint,
        )
        await sink.emit(
            {
                "type": AgentEventType.DESKTOP_CONTROL_APPROVAL_REQUEST,
                "data": {
                    "request_id": request_id,
                    "reason": reason,
                    "operation": operation,
                    "app_name": app_name,
                    "window_title": window_title,
                    "app_id": app_id,
                    "require_app_approval": require_app_approval,
                    "timeout_seconds": timeout_seconds,
                    "fingerprint": fingerprint,
                    "changed_since_last_grant": changed,
                },
            }
        )

        try:
            await asyncio.wait_for(pending.event.wait(), timeout=timeout_seconds)
        except TimeoutError:
            if pending.result is not None:
                return self._settle_user_decision(
                    pending=pending,
                    request_id=request_id,
                    trust_key=trust_key,
                    fingerprint=fingerprint,
                    operation=operation,
                    app_name=app_name,
                    app_id=app_id,
                    require_app_approval=require_app_approval,
                    task_id=effective_task_id,
                )
            DesktopApprovalRegistry._settle_timeout(request_id)
            DesktopApprovalRegistry.record_decision(
                request_id=request_id,
                trust_key=trust_key,
                fingerprint=fingerprint,
                operation=operation,
                decision="timeout",
            )
            await emit_withdraw_card(sink, request_id=request_id)
            return ForegroundPermissionResult(granted=False)

        result = pending.result or ForegroundPermissionResult(granted=False)
        return self._settle_user_decision(
            pending=pending,
            request_id=request_id,
            trust_key=trust_key,
            fingerprint=fingerprint,
            operation=operation,
            app_name=app_name,
            app_id=app_id,
            require_app_approval=require_app_approval,
            result=result,
            task_id=effective_task_id,
        )

    def _settle_user_decision(
        self,
        *,
        pending: _PendingApproval,
        request_id: str,
        trust_key: str,
        fingerprint: str,
        operation: str,
        app_name: str,
        app_id: str,
        require_app_approval: bool,
        result: ForegroundPermissionResult | None = None,
        task_id: str = "",
    ) -> ForegroundPermissionResult:
        """Apply one explicit user decision (grant persists, denial endures).

        Recovery denials (E2E/dev reset) and timeouts never become durable:
        only a human refusal finalizes the key for the session.
        """
        decided = result if result is not None else pending.result
        if decided is None:
            return ForegroundPermissionResult(granted=False)
        if decided.granted:
            if trust_key:
                if len(self._last_grants) >= _MAX_GRANTS:
                    self._last_grants.pop(next(iter(self._last_grants)))
                self._last_grants[trust_key] = (fingerprint, time.monotonic())
            if app_name.strip() and require_app_approval and trust_key:
                if decided.scope == ForegroundPermissionScope.session:
                    self._session_approved_keys.add(trust_key)
                elif decided.scope == ForegroundPermissionScope.always:
                    self._persist_app(app_name, app_id)
                elif decided.scope == ForegroundPermissionScope.envelope:
                    envelope_task_id = (task_id or self._task_id).strip() or request_id
                    self._envelope_manager.register_envelope(
                        IntentEnvelopeSpec(
                            task_id=envelope_task_id,
                            allowed_app_names=(app_name.strip(),),
                            allowed_app_ids=(app_id.strip(),) if app_id.strip() else (),
                            max_actions=30,
                            idle_timeout_seconds=180.0,
                        )
                    )
                    asyncio.create_task(self._envelope_manager.emit_progress(envelope_task_id))
            DesktopApprovalRegistry.record_decision(
                request_id=request_id,
                trust_key=trust_key,
                fingerprint=fingerprint,
                operation=operation,
                decision="granted",
                scope=decided.scope.value,
            )
            return decided
        if pending.decided_by == "user" and trust_key:
            self._denied_session_keys.add(deny_key_for(trust_key=trust_key, fingerprint=fingerprint))
            DesktopApprovalRegistry.record_decision(
                request_id=request_id,
                trust_key=trust_key,
                fingerprint=fingerprint,
                operation=operation,
                decision="denied",
                reason=pending.deny_reason,
            )
        return decided
