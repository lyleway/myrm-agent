"""Per-vault lock of the edits that read a concept page, decide, then write it across awaits.

[INPUT]
- asyncio (POS: standard library lock)
- pathlib::Path (POS: vault directory the lock belongs to)

[OUTPUT]
- vault_lock: the asyncio lock of one vault directory, held by the apply service and by draft approval

[POS]
The apply service and the approval of a pending draft both read a page, decide, and write it with awaits in
between. Each holds this lock for all three steps, so the other cannot land between its read and its write.
It excludes only its holders and is not reentrant: a holder must not call another holder. It is keyed by the
resolved directory, so every ``WikiStructure`` opened on the same vault shares one lock.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

_VAULT_LOCKS: dict[str, asyncio.Lock] = {}


def vault_lock(base_dir: Path) -> asyncio.Lock:
    """Return the lock of the vault at ``base_dir``, creating it on first use."""
    key = str(base_dir.resolve())
    lock = _VAULT_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _VAULT_LOCKS[key] = lock
    return lock
