"""@input: atexit, hashlib, json, os, sys, tempfile (stdlib), cdp_chat.support::put_config_value (POS: [T] backend config write)
@output: remember_provider_config_for_restore()
@pos: [T] Developer provider-config snapshot for the LIVE Chrome E2E lanes: snapshot on seed, refcounted restore at exit
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

_SNAPSHOT_FILE_NAME = "e2e-provider-seed.json"
# Default snapshot directory when MYRM_DATA_DIR is unset. Mirrors `dev_default_data_dir()` in
# scripts/dev/lib/dev_state_paths.sh; the two values must stay equal.
_SHARED_DEV_DATA_DIR = "~/.local/share/myrm-dev/data"

# ---------------------------------------------------------------------------
# Restore the developer's own provider config after the E2E lane finished.
#
# A LIVE Chrome E2E lane may run against the shared dev backend and has to own the default model
# (live-agent tests send no modelSelection). Without a restore the developer's own providers (including
# their API keys) stay replaced by the E2E endpoints, and the local instance ends up with no usable model.
#
# The snapshot is reference-counted: the first seeding process snapshots the current config, every seeding
# process counts in, and the last one out restores it. Parallel E2E lanes therefore keep the seeded config
# until the last of them exits.
# ---------------------------------------------------------------------------


def _snapshot_path(api_url: str) -> Path:
    """Snapshot file for one runtime; a shared state dir keeps one file per backend.

    The api_url is hashed into the file name so that a lane seeding an isolated runtime and a lane
    seeding the shared backend never share (and overwrite) one snapshot file.
    """
    state_dir = Path(os.environ.get("MYRM_DATA_DIR", _SHARED_DEV_DATA_DIR)).expanduser()
    digest = hashlib.sha256(api_url.strip().encode()).hexdigest()[:12]
    return state_dir / f"{_SNAPSHOT_FILE_NAME}.{digest}"


def _read_snapshot(path: Path) -> dict[str, object] | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _write_snapshot(path: Path, value: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp") as handle:
        json.dump(value, handle, ensure_ascii=False)
        temp_path = Path(handle.name)
    temp_path.replace(path)


def remember_provider_config_for_restore(current: dict[str, object], *, api_url: str) -> None:
    """Snapshot the current provider config (first writer wins) and count this process in."""
    path = _snapshot_path(api_url)
    snapshot = _read_snapshot(path)
    if snapshot is None:
        snapshot = {
            "api_url": api_url,
            "holders": 0,
            "providers": current,
        }
    snapshot["holders"] = int(snapshot.get("holders") or 0) + 1
    _write_snapshot(path, snapshot)
    atexit.register(_release_provider_config_restore, str(path))


def _release_provider_config_restore(path_str: str) -> None:
    """Count this process out; the last one out restores the developer's config, then drops the snapshot."""
    path = Path(path_str)
    snapshot = _read_snapshot(path)
    if snapshot is None:
        return
    holders = int(snapshot.get("holders") or 0) - 1
    if holders > 0:
        snapshot["holders"] = holders
        _write_snapshot(path, snapshot)
        return

    api_url = str(snapshot.get("api_url") or "")
    providers = snapshot.get("providers")
    if isinstance(providers, dict) and api_url:
        try:
            from cdp_chat.support import put_config_value

            put_config_value("providers", providers, api_url=api_url)
        except Exception as error:  # noqa: BLE001 - exit hook must not raise; the failure is reported below
            # The snapshot is the only copy of the developer's providers, so it is kept. Resetting the holder
            # count lets the next seeding process count in again and retry the restore.
            snapshot["holders"] = 0
            _write_snapshot(path, snapshot)
            sys.stderr.write(f"E2E provider restore failed; the developer's providers are kept in {path}: {error}\n")
            return
    path.unlink(missing_ok=True)
