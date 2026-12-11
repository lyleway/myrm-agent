"""Atomic CAS cancellation for persisted pending outbound deliveries.

[INPUT]
- .storage::_resolve_entry_path, _queued_delivery_from_pending_dict, ack_delivery (POS: queue file layout & delete)

[OUTPUT]
- delivery_cas_lock: per-delivery async lock synchronizing mark_attempting and cancel
- cancel_delivery_if_pending: delete only when phase is still ``pending`` (returns False if ``attempting`` or gone)

[POS]
Leaf helper kept separate from ``storage.py`` (baseline line ceiling) to implement R14 CAS cancel.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING

from .storage import (
    QUEUE_DIRNAME,
    _queued_delivery_from_pending_dict,
    _resolve_entry_path,
    ack_delivery,
)

if TYPE_CHECKING:
    from myrm_agent_harness.toolkits.storage.base import StorageProvider

_CAS_LOCKS: dict[str, asyncio.Lock] = {}


def delivery_cas_lock(delivery_id: str) -> asyncio.Lock:
    """Return the per-delivery async lock serializing phase transition vs cancel."""
    lock = _CAS_LOCKS.get(delivery_id)
    if lock is None:
        lock = asyncio.Lock()
        _CAS_LOCKS[delivery_id] = lock
    return lock


async def cancel_delivery_if_pending(
    delivery_id: str,
    *,
    base_dir: Path | None = None,
    storage_provider: StorageProvider | None = None,
) -> bool:
    """Cancel a queued delivery iff it is still in ``pending`` phase.

    Returns True when the delivery was deleted while still ``pending``; False when it had
    already entered ``attempting`` or was already acknowledged/removed.
    """
    async with delivery_cas_lock(delivery_id):
        if storage_provider is not None:
            key = f"{QUEUE_DIRNAME}/{delivery_id}.json"
            try:
                content = await storage_provider.read_text(key)
                data = json.loads(content)
            except Exception:
                return False
            delivery = _queued_delivery_from_pending_dict(data)
            if delivery.phase != "pending":
                return False
            await ack_delivery(delivery_id, storage_provider=storage_provider)
            return True

        if base_dir is not None:
            file_path = _resolve_entry_path(delivery_id, base_dir)
            if not file_path.is_file():
                return False
            try:
                with file_path.open(encoding="utf-8") as handle:
                    data = json.load(handle)
                delivery = _queued_delivery_from_pending_dict(data)
            except Exception:
                return False
            if delivery.phase != "pending":
                return False
            await ack_delivery(delivery_id, base_dir=base_dir)
            return not file_path.exists()

        return False
