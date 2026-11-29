"""Whether a terminal may be opened for a connection: the one decision REST and the WebSocket share.

[INPUT]
- starlette.requests::HTTPConnection (POS: the common base of a request and a WebSocket, which carries the middleware's state)
- app.core.security.host_trust::trust_zone_of (POS: where the authentication middleware says a connection came from)
- app.services.terminal::Unavailable, terminal_unavailable (POS: the reasons no terminal is offered)

[OUTPUT]
- connection_unavailable: the reason no terminal is offered to this connection, or ``None``

[POS]
Reads where the authentication middleware says a connection came from and asks the service whether a terminal may be
offered there. A connection the middleware did not describe is treated as one of unknown origin.
"""

from __future__ import annotations

from starlette.requests import HTTPConnection

from app.core.security.host_trust import trust_zone_of
from app.services.terminal import Unavailable, terminal_unavailable


def connection_unavailable(connection: HTTPConnection) -> Unavailable | None:
    return terminal_unavailable(trust_zone_of(connection))
