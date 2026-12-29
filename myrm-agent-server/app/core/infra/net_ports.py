"""Local TCP port selection helpers.

[INPUT]
- socket (POS: 端口占用探测)

[OUTPUT]
- find_available_port: prefer the requested port, otherwise let the OS pick a free one

[POS]
Shared startup helper for the server entrypoint; keeps port probing independent from removed frontend processes.
"""

from __future__ import annotations

import socket


def find_available_port(preferred: int, host: str = "127.0.0.1") -> int:
    """Find an available port, preferring the given one."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, preferred))
            return preferred
    except OSError:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, 0))
            addr = s.getsockname()
            return int(addr[1])


__all__ = ["find_available_port"]
