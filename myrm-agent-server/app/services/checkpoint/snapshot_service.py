"""Workspace snapshot interceptor: one restore point per agent turn.

[INPUT]
myrm_agent_harness.agent.file_snapshot::create_file_snapshot_store (POS: Factory for snapshot store.)
myrm_agent_harness.agent.file_snapshot::FileSnapshotProtocol (POS: Protocol for snapshot operations.)
myrm_agent_harness.agent.file_snapshot.types::SnapshotTrigger (POS: Snapshot trigger enum.)
myrm_agent_harness.api::PrivacyFailClosedLadder, PrivacyLadderVerdict (POS: 3-level privacy ladder.)
myrm_agent_harness.toolkits.code_execution.interceptor::ExecutionInterceptor, ActionPayload (POS: Protocol for intercepting code execution actions, and the details each one carries.)
app.services.checkpoint.task_airbag_service::get_task_airbag_service (POS: Airbag that external effects are attributed to.)
app.services.checkpoint.snapshot_effects::SnapshotEffectLedger, get_snapshot_effect_ledger (POS: External effects of each restore point.)

[OUTPUT]
SnapshotInterceptor: Server-layer business orchestration for workspace snapshots.
get_snapshot_interceptor: The process-wide interceptor instance.

[POS]
Server-layer snapshot interceptor. Takes one restore point per (workspace, turn): at the start of the turn
(``begin_turn``, in the background while the model's first request is in flight) or, for a turn that did not start
through it, at the turn's first action (``before_action``, which every shell command, Python run, file write and
delete reports). No action is judged: a command line does not tell whether it changes files. An action finds the
turn's restore point done or waits for what is left of it, 3 s at most. The ``snapshot_created`` SSE event goes out
once the snapshot is stored, and only for a new restore point (a workspace unchanged since the last one reuses it).
Handles per-turn dedup, SSE events and multi-agent metadata binding; delegates actual storage to harness-layer
FileSnapshotProtocol implementations (ShadowGit or LocalFile) via factory. External effects reported by the harness
are attributed on every call, because a turn that is snapshotted once may still reach outside the workspace many times:
to the session's task airbag, and to the turn's restore point in the effect ledger (held until the restore point exists
when the action arrives before it is stored, dropped when the workspace is refused).
"""

import asyncio
import logging
from collections import OrderedDict, defaultdict
from collections.abc import Sequence

from myrm_agent_harness.agent.file_snapshot import create_file_snapshot_store
from myrm_agent_harness.agent.file_snapshot.protocols import FileSnapshotProtocol
from myrm_agent_harness.agent.file_snapshot.types import SnapshotTrigger
from myrm_agent_harness.api import PrivacyFailClosedLadder, PrivacyLadderVerdict, PrivacyScope
from myrm_agent_harness.toolkits.code_execution.interceptor import ActionPayload, ExecutionInterceptor

from app.services.checkpoint.snapshot_effects import SnapshotEffectLedger, get_snapshot_effect_ledger
from app.services.checkpoint.task_airbag_service import get_task_airbag_service

logger = logging.getLogger(__name__)

_workspace_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

_MAX_CACHED_TURNS = 512
_MAX_CACHED_WORKSPACES = 512

# How long an action waits for its turn's restore point before it runs anyway; the snapshot goes on in the background.
_ACTION_WAIT_S = 3.0

# The trigger a restore point carries, by the action it was taken for; ``turn_start`` is the one ``begin_turn`` takes.
_TRIGGER_MAP: dict[str, SnapshotTrigger] = {
    "turn_start": SnapshotTrigger.TURN_START,
    "bash": SnapshotTrigger.EXECUTE_TERMINAL,
    "python": SnapshotTrigger.EXECUTE_TERMINAL,
    "file_write": SnapshotTrigger.WRITE_FILE,
    "file_delete": SnapshotTrigger.DELETE_FILE,
}

_interceptor_singleton: "SnapshotInterceptor | None" = None


def get_snapshot_interceptor() -> "SnapshotInterceptor":
    """Return the process-wide snapshot interceptor instance.

    A single instance keeps the per-turn dedup cache (`_snapshotted_turns`)
    alive across agent creations; re-instantiating on every agent setup would
    reset the cache and duplicate snapshots for the same turn.
    """
    global _interceptor_singleton
    if _interceptor_singleton is None:
        _interceptor_singleton = SnapshotInterceptor()
    return _interceptor_singleton


def _remember[K, V](cache: OrderedDict[K, V], key: K, value: V, limit: int) -> None:
    """Record an entry under a bounded LRU cache; the least recently used entries beyond ``limit`` are dropped."""
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > limit:
        cache.popitem(last=False)


class SnapshotInterceptor(ExecutionInterceptor):
    """Takes the workspace snapshot that protects a turn's actions.

    Business orchestration only — storage is delegated to harness-layer
    FileSnapshotProtocol implementations via create_file_snapshot_store().
    """

    def __init__(self, ledger: SnapshotEffectLedger | None = None) -> None:
        self._snapshotted_turns: OrderedDict[tuple[str, str], bool] = OrderedDict()
        self._last_snapshot_ids: OrderedDict[str, str] = OrderedDict()
        # The restore point of each turn that has one, and the effects an action reported before it was stored.
        self._turn_snapshot_ids: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._pending_effects: OrderedDict[tuple[str, str], tuple[str, ...]] = OrderedDict()
        self._ledger = ledger or get_snapshot_effect_ledger()
        # Tasks nothing awaits; the set keeps them from being collected before they finish.
        self._background_snapshots: set[asyncio.Task[None]] = set()
        self._store: FileSnapshotProtocol | None = None

    def _mark_turn_snapshotted(self, cache_key: tuple[str, str]) -> None:
        """Record a snapshotted turn under a bounded LRU cache.

        The cache only guards against duplicate snapshots within the same turn,
        so evicting the least recently used entries keeps the process bounded
        on long-running servers without affecting correctness.
        """
        _remember(self._snapshotted_turns, cache_key, True, _MAX_CACHED_TURNS)

    async def _get_store(self) -> FileSnapshotProtocol:
        if self._store is None:
            self._store = await create_file_snapshot_store()
        return self._store

    def begin_turn(self, chat_id: str, workspace_path: str, turn_id: str, agent_id: str) -> None:
        """Start the turn's snapshot in the background, while the model's first request is in flight.

        ``workspace_path`` is the text the harness reports its actions under, and ``turn_id`` the message id it binds
        for the turn; with both equal the turn's actions find this snapshot done, or wait for what is left of it
        (same workspace lock, same turn mark). It never blocks the turn and never aborts it.
        """
        cache_key = (workspace_path, turn_id)
        if cache_key in self._snapshotted_turns or self._blocking_verdict(workspace_path, workspace_path) is not None:
            return
        task = asyncio.create_task(
            self._safe_snapshot_with_lock(
                workspace_path, "turn_start", chat_id, agent_id, turn_id, cache_key, {"agent_id": agent_id}
            )
        )
        self._background_snapshots.add(task)
        task.add_done_callback(self._background_snapshots.discard)

    async def before_action(self, workspace_path: str, action_type: str, payload: ActionPayload) -> None:
        """Called by Harness before a shell command, a Python run, a file write or a file delete."""
        session_id = payload.get("session_id")
        if not session_id:
            return

        external_effects = payload.get("external_effects", [])
        if external_effects:
            get_task_airbag_service().record_session_external_effects(session_id, external_effects)

        from myrm_agent_harness.agent.meta_tools.file_ops.observers.snapshot_observer import (
            get_bound_message_id,
        )

        turn_id = get_bound_message_id() or "unknown_turn"
        cache_key = (workspace_path, turn_id)

        if cache_key not in self._snapshotted_turns:
            # A target the privacy ladder forbids gets no restore point. Stopping the action is not this hook's to
            # do: the harness logs whatever a hook raises and runs the action anyway.
            if self._blocking_verdict(workspace_path, payload.get("path") or workspace_path) is not None:
                return

            agent_id = self._current_agent_id()
            snapshot_task = asyncio.create_task(
                self._safe_snapshot_with_lock(
                    workspace_path, action_type, session_id, agent_id, turn_id, cache_key, {"agent_id": agent_id}
                )
            )
            try:
                await asyncio.wait_for(asyncio.shield(snapshot_task), timeout=_ACTION_WAIT_S)
            except asyncio.TimeoutError:
                logger.warning("Snapshot creation for %s exceeded %gs, continuing in background", workspace_path, _ACTION_WAIT_S)
            except Exception as e:
                logger.warning("Snapshot creation error: %s", e)

        if external_effects:
            await self._attribute_effects(cache_key, external_effects)

    async def _attribute_effects(self, cache_key: tuple[str, str], effects: Sequence[str]) -> None:
        """Record ``effects`` on the turn's restore point, or hold them until it is stored.

        A turn the store refused has no restore point and never will, so its effects are dropped.
        """
        snapshot_id = self._turn_snapshot_ids.get(cache_key)
        if snapshot_id is not None:
            await self._ledger.add(snapshot_id, effects)
        elif cache_key not in self._snapshotted_turns:
            held = self._pending_effects.get(cache_key, ())
            _remember(self._pending_effects, cache_key, (*held, *effects), _MAX_CACHED_TURNS)

    @staticmethod
    def _blocking_verdict(workspace_path: str, target_file: str) -> PrivacyLadderVerdict | None:
        """The privacy ladder's verdict when it forbids a snapshot for this target (logged), else None."""
        scope = PrivacyScope(workspace_root=workspace_path)
        verdict = PrivacyFailClosedLadder.evaluate(target_path=target_file, scope=scope)
        if verdict.is_allowed:
            return None
        logger.warning(
            "[SnapshotInterceptor] Privacy ladder blocked snapshot on %s (level=%s, type=%s): %s",
            target_file,
            verdict.level,
            verdict.violation_type,
            verdict.reason,
        )
        return verdict

    @staticmethod
    def _current_agent_id() -> str:
        """Best-effort agent id from the current turn context; unknown when unset."""
        try:
            from app.ai_agents.general_agent.context import get_current_agent_id

            return get_current_agent_id() or "unknown_agent"
        except Exception:
            return "unknown_agent"

    async def _safe_snapshot_with_lock(
        self,
        workspace_path: str,
        action_type: str,
        chat_id: str,
        agent_id: str,
        turn_id: str,
        cache_key: tuple[str, str],
        metadata: dict[str, object],
    ) -> None:
        """Acquire lock and perform snapshot safely."""
        lock = _workspace_locks[workspace_path]
        async with lock:
            if cache_key in self._snapshotted_turns:
                return

            try:
                store = await self._get_store()
                trigger = _TRIGGER_MAP.get(action_type, SnapshotTrigger.MANUAL)

                snapshot_id = await store.take_snapshot(
                    working_dir=workspace_path,
                    trigger=trigger,
                    metadata=metadata,
                )

                self._mark_turn_snapshotted(cache_key)
                _remember(self._turn_snapshot_ids, cache_key, snapshot_id, _MAX_CACHED_TURNS)
                held = self._pending_effects.pop(cache_key, ())
                if held:
                    await self._ledger.add(snapshot_id, held)
                # A workspace unchanged since the last restore point gets that restore point back, which is no news.
                if self._last_snapshot_ids.get(workspace_path) != snapshot_id:
                    _remember(self._last_snapshot_ids, workspace_path, snapshot_id, _MAX_CACHED_WORKSPACES)
                    await self._emit_snapshot_event(chat_id, action_type, agent_id)
            except ValueError as e:
                # The store refuses this workspace for good (missing, root or home directory, too many files);
                # asking again within the turn would repeat the refusal and the file walk behind it.
                self._mark_turn_snapshotted(cache_key)
                self._pending_effects.pop(cache_key, None)
                logger.warning("No snapshot for %s: %s", workspace_path, e)
            except Exception as e:
                logger.error("Failed to create snapshot for %s: %s", workspace_path, e)

    async def _emit_snapshot_event(self, chat_id: str, action_type: str, agent_id: str) -> None:
        """Tell the frontend a snapshot was created: it raises the notice and refreshes the snapshot list."""
        try:
            from app.services.event.app_event_bus import AppEvent, AppEventType, get_event_bus

            get_event_bus().publish(
                AppEvent(
                    event_type=AppEventType.SYSTEM_NOTIFICATION,
                    data={
                        "meta_data": {
                            "type": "snapshot_created",
                            "action": action_type,
                            "chat_id": chat_id,
                            "agent_id": agent_id,
                        },
                    },
                )
            )
        except Exception as e:
            logger.debug("Failed to emit snapshot event: %s", e)
