"""Startup sweep of the state files of retired features.

[INPUT]
- myrm_agent_harness.api::resolve_workspace_state_dir (POS: the state root this process writes to)

[OUTPUT]
- sweep_retired_state_files: delete the retired state files that exist in the state root and return how many were removed

[POS]
Runs once per boot from the lifespan, in the desktop sidecar and the server alike. No feature reads or writes these
files, so the sweep is a no-op once they are gone. Only the active state root is swept: a path built outside the
resolver would reach the real user's data from an isolated run. Blocking file I/O: call it through asyncio.to_thread.
"""

import logging

from myrm_agent_harness.api import resolve_workspace_state_dir

logger = logging.getLogger(__name__)

_RETIRED_STATE_FILES = ("domain_metrics.json", "site_experience.json")


def sweep_retired_state_files() -> int:
    """Delete every retired state file in the state root; return how many were removed.

    A file that cannot be removed is logged and skipped, so one file cannot stop the sweep of the others.
    """
    state_root = resolve_workspace_state_dir()
    removed = 0
    for name in _RETIRED_STATE_FILES:
        path = state_root / name
        try:
            path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            logger.warning("Could not remove retired state file %s: %s", path, exc)
            continue
        removed += 1
    return removed
