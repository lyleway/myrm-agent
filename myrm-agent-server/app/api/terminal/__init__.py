"""[INPUT]
- .router::router

[OUTPUT]
- router: Interactive terminal endpoints under /terminal

[POS]
Package entry point for app.api.terminal.
"""

from .router import router

__all__ = ["router"]
