# app/api/terminal/

## Overview
HTTP and WebSocket endpoints of the interactive terminal, mounted under `/terminal`. The layer owns status codes and the wire protocol; what a terminal runs, where, and for whom is decided by `services/terminal/`.

| Endpoint | Purpose |
|----------|---------|
| `GET /terminal/availability` | Whether a terminal can be opened for this connection and, if not, why (`deployment`, `remote` or `host`), so a client falls back to the command console. The one endpoint that never refuses. |
| `POST /terminal/sessions` | Open a shell (in a chat's workspace) or an agent's login (`kind: "login"`, `backend`, optional `account`, `remote`). |
| `GET /terminal/sessions` | List the caller's terminals, optionally of one chat. |
| `DELETE /terminal/sessions/{id}` | End a terminal. |
| `WS /terminal/sessions/{id}/stream` | Watch and type: binary frames both ways, a `resize` text frame in, an `exit` text frame out. |

Design decisions:
1. **A terminal is offered to a trusted connection only.** `gate.connection_unavailable` reads the trust zone the authentication middleware set (`request.state` or `ws.state`) and asks `terminal_unavailable()`: the deployment first (403, no shell here), then the connection (403, a public ingress or remote bind, where the agent's own shell tool is withheld too, or an origin the middleware did not describe), then the machine (503, no pseudo terminal facility). The WebSocket is accepted and closed with 4403, because a close before the handshake reaches a browser as an indistinguishable 1006.
2. **Closing the socket never ends the terminal.** Only `DELETE`, the process, or the retention timers do.
3. **The sender runs inline and the receiver is a task that closes the attachment when it ends.** The handler's cleanup does not wait, so a cancelled handler (shutdown, a test client leaving) still lets go of the terminal.
4. **Ownership comes from the authenticated user.** `request.state.user_id` for REST, `ws.state.user_id` (set by the WebSocket auth middleware) for the stream; a terminal of another user answers like a missing one.
5. **The stream is not reachable with a mobile pair token.** `remote_access/mobile_gate.py` does not list the terminal paths.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | The terminal router export. | ✅ |
| `gate.py` | Core | `connection_unavailable`: the one decision REST and the WebSocket share, from the connection's trust zone. | ✅ |
| `router.py` | Router | The REST endpoints and the mapping from each service failure to a status code; includes the stream router under `/sessions`. | ✅ |
| `schemas.py` | Models | `TerminalAvailability`, `CreateTerminalRequest` (a login needs a backend, a shell must not carry one), `TerminalSessionResponse`, `ResizeFrame` bounded by the harness's largest dimension. | ✅ |
| `stream.py` | WebSocket | The stream: origin check, availability gate, ownership, replay then live output, input, resize and the close codes (1000 ended, 1007 bad frame, 1013 too slow, 4403 unavailable, 4404 unknown terminal). | ✅ |
