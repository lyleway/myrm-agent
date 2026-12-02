"""Session lease for work the server runs by itself.

[OUTPUT]
- server_turn_lease: reserve the chat, register the turn's cancel token, give both back on exit
- hold_chat: reserve the chat alone for a rewrite of its history, give it back on exit
- is_chat_held: whether the gateway holds the chat right now, for a turn or for a rewrite

[POS]
Facade of the ``turn_lease`` package; callers import from here.
"""

from app.services.agent.turn_lease.lease import hold_chat, is_chat_held, server_turn_lease

__all__ = ["hold_chat", "is_chat_held", "server_turn_lease"]
