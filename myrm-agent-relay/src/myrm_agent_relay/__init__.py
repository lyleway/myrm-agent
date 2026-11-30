"""Self-hosted relay between a paired phone and a Myrm desktop.

[POS]
Public surface: ``RelayApp`` (the ASGI application) and ``RelayConfig``. Run it with ``python -m myrm_agent_relay``.
"""

from myrm_agent_relay.asgi import RelayApp
from myrm_agent_relay.config import RelayConfig

__all__ = ["RelayApp", "RelayConfig"]
