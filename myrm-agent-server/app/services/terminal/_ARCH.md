# app/services/terminal/

## Overview
Interactive terminals the product offers its users: the user's own shell in a workspace, or the login command of an external agent's CLI. Each runs on a real pseudo terminal that a client attaches to and leaves again without ending it. A deployment that gives its users no shell, or a machine that cannot host a pseudo terminal, opens none.

```
shell_launch / login_launch ─► TerminalManager.create ─► open_terminal (harness) ─► TerminalSession (pumps the terminal)
                                                                                     ├─ Scrollback   (what a late client is shown)
                                                                                     └─ Attachment×N (one per watching client)
```

Design decisions:
1. **The terminal is always read.** A session pumps the pseudo terminal into the scrollback whether or not a client is attached, so a closed browser tab never stalls the shell through flow control.
2. **A slow client is dropped, never waited for.** An `Attachment` is bounded in bytes; past the bound it ends as dropped and the client attaches again, brought up to date from the scrollback.
3. **A terminal belongs to its user.** Another user's id is the same as no id (`TerminalNotFoundError`).
4. **Nothing runs while there is nothing to keep.** Detached and ended sessions are each ended by a timer of their own; there is no sweeper task.
5. **The environment is the server's child environment, not the server's own.** Shared system and toolchain variables, no secret; the server's virtualenv is left out of `PATH`; `TERM`, `COLORTERM` and a UTF-8 locale are set for the emulator.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| `__init__.py` | Package | The package surface: availability, errors, launches, the manager and the session types. | ✅ |
| `availability.py` | Core | `terminal_unavailable(trust_zone)`: the deployment decides first (`allows_interactive_terminal`), then the connection (a zone that withholds shell tools, or none known, is refused), then whether the host can create pseudo terminals; the availability answer, the REST gate and the WebSocket gate all ask it. | ✅ |
| `errors.py` | Core | `TerminalError` and its subclasses, and `LaunchFailure`, the reason a launch could not be resolved, so the API layer picks the status code without parsing a message. | ✅ |
| `launch.py` | Core | `shell_launch` (the user's shell, in a chat's workspace root or the home directory) and `login_launch` (an installed agent CLI's login command in the account's isolated home, refused where the deployment runs no agent) resolve a `Launch`; `terminal_env` builds the environment. | ✅ |
| `scrollback.py` | Core | `Scrollback`: the latest output, bounded in bytes, cut to the next line or whole character so a replay never opens inside an escape sequence or a character. | ✅ |
| `attachment.py` | Core | `Attachment`: one client's view, the replay then the live output, bounded; a client that has not collected the last bytes is dropped. | ✅ |
| `session.py` | Core | `TerminalSession`: owns the pseudo terminal and always reads it; attach and detach change nothing about the process, `close` ends it (hang-up, then the tree is killed); `SessionInfo` is what a client lists. | ✅ |
| `manager.py` | Core | `TerminalManager`: per-user and server-wide limits, ownership, retention timers for detached and ended sessions; `terminal_manager()` is the server's instance and `close_all_terminals()` ends every terminal at shutdown. | ✅ |
