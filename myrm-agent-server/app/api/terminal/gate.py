"""Whether a terminal may be opened for a connection: the one decision REST and the WebSocket share.

[INPUT]
- starlette.requests::HTTPConnection (POS: the common base of a request and a WebSocket, which carries the middleware's state)
- app.services.terminal::Unavailable, terminal_unavailable (POS: the reasons no terminal is offered)

[OUTPUT]
- connection_unavailable: the reason no terminal is offered to this connection, or ``None``

[POS]
Reads where the authentication middleware says a connection came from and asks the service whether a terminal may be
offered there. A connection the middleware did not describe is treated as one of unknown origin.
"""

from __future__ import annotations

from starlette.requests import HTTPConnection

from app.services.terminal import Unavailable, terminal_unavailable


def connection_unavailable(connection: HTTPConnection) -> Unavailable | None:
    zone = getattr(connection.state, "trust_zone", None)
    return terminal_unavailable(zone if isinstance(zone, str) else None)
