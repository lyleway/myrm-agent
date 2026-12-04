"""External effects of each restore point: what a file restore leaves in place.

A restore point is taken at the start of a turn, before the actions that reach outside the workspace (a database write, a
container or cloud call, a network mutation, a publish) have run, and a stored restore point cannot be amended. The
ledger holds what the actions of the turn reported, by restore point, so the snapshot card and the rollback notice can
say which operations a restore does not undo.

[INPUT]
- myrm_agent_harness.api::resolve_data_dir (POS: Single entry point for the Myrm state root; harness and server code derive every state path from it.)
- myrm_agent_harness.infra.atomic_write::async_atomic_write (POS: Crash-safe file replace.)

[OUTPUT]
- SnapshotEffectLedger: the effect categories by restore point id, kept in memory and in one JSON file.
- get_snapshot_effect_ledger: The process-wide ledger.

[POS]
Server-layer record beside the snapshot interceptor (which writes it) and the checkpoint API (which reads it). It holds
the newest ``_MAX_ENTRIES`` restore points; an older one reads as having no effects.
"""

import asyncio
import json
import logging
from collections import OrderedDict
from collections.abc import Iterable
from pathlib import Path

from myrm_agent_harness.api import resolve_data_dir
from myrm_agent_harness.infra.atomic_write import async_atomic_write

logger = logging.getLogger(__name__)

_MAX_ENTRIES = 1000
_FILE_NAME = "snapshot_effects.json"

_ledger_singleton: "SnapshotEffectLedger | None" = None


def get_snapshot_effect_ledger() -> "SnapshotEffectLedger":
    """Return the process-wide ledger, so the interceptor that writes and the API that reads see the same one."""
    global _ledger_singleton
    if _ledger_singleton is None:
        _ledger_singleton = SnapshotEffectLedger()
    return _ledger_singleton


def _read_entries(path: Path) -> OrderedDict[str, tuple[str, ...]]:
    """The entries a file holds, oldest first; a file that is missing or unreadable holds none."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return OrderedDict()
    except (OSError, ValueError):
        logger.warning("Snapshot effect ledger %s is unreadable, starting empty", path, exc_info=True)
        return OrderedDict()
    if not isinstance(raw, dict):
        logger.warning("Snapshot effect ledger %s holds no object, starting empty", path)
        return OrderedDict()
    return OrderedDict(
        (snapshot_id, tuple(effects))
        for snapshot_id, effects in raw.items()
        if isinstance(effects, list) and all(isinstance(effect, str) for effect in effects)
    )


class SnapshotEffectLedger:
    """The effect categories reported for each restore point, kept in memory and mirrored to one JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._entries: OrderedDict[str, tuple[str, ...]] | None = None
        # One writer at a time, each writing the entries as they stand when it gets the lock, so the file never
        # ends on an older state than the memory.
        self._write_lock = asyncio.Lock()

    def _file(self) -> Path:
        return self._path or resolve_data_dir() / "checkpoint" / _FILE_NAME

    def _loaded(self) -> OrderedDict[str, tuple[str, ...]]:
        if self._entries is None:
            self._entries = _read_entries(self._file())
        return self._entries

    def get(self, snapshot_id: str) -> tuple[str, ...]:
        """The effect categories reported for ``snapshot_id``, in the order they first came; none for an unknown one."""
        return self._loaded().get(snapshot_id, ())

    async def add(self, snapshot_id: str, effects: Iterable[str]) -> None:
        """Record ``effects`` on ``snapshot_id`` next to the ones it has, and write the ledger when something is new."""
        entries = self._loaded()
        known = entries.get(snapshot_id, ())
        merged = (*known, *(effect for effect in dict.fromkeys(effects) if effect not in known))
        if merged == known:
            return
        entries[snapshot_id] = merged
        entries.move_to_end(snapshot_id)
        while len(entries) > _MAX_ENTRIES:
            entries.popitem(last=False)
        await self._persist()

    async def _persist(self) -> None:
        async with self._write_lock:
            payload = json.dumps({snapshot_id: list(effects) for snapshot_id, effects in self._loaded().items()})
            try:
                await async_atomic_write(self._file(), payload)
            except OSError:
                # The memory stays right for this process; the next change writes the whole ledger again.
                logger.warning("Snapshot effect ledger %s could not be written", self._file(), exc_info=True)
