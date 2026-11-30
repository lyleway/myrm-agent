"""Self-hosted relay link: this desktop dials out to a relay the user runs, and phones reach it through there.

[POS]
Package surface: the manager and its status types are what the settings API, the lifespan and the link builders use;
the wire codec, policy and streams stay internal.
"""

from app.remote_access.relay.config import RelayConfigError
from app.remote_access.relay.connector import LinkState
from app.remote_access.relay.manager import RelayManager, RelayStatus, get_relay_manager

__all__ = ["LinkState", "RelayConfigError", "RelayManager", "RelayStatus", "get_relay_manager"]
