"""SPA tracker script loader.

[INPUT]
- tracker.js (bundled asset in same directory)

[OUTPUT]
- get_spa_tracker_script(): Load and return the tracker.js script content (successful reads are cached, failed reads are not).

[POS]
Loader of the page-side SPA tracker. The context factory registers the script as an init script, so every document of a context carries it.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _read_tracker() -> str:
    # Raising keeps a failed read out of the cache: caching its fallback would leave every later
    # context in the process without the tracker after one transient read error.
    return (Path(__file__).parent / "tracker.js").read_text(encoding="utf-8")


def get_spa_tracker_script() -> str:
    """Load and return the tracker.js script content ("" when it cannot be read; the next call retries)."""
    try:
        return _read_tracker()
    except Exception as e:
        logger.error(f"Failed to load tracker.js: {e}")
        return ""
