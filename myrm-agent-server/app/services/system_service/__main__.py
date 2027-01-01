"""Module entry point: `python -m app.services.system_service ...`.

[INPUT]
- argv from `scripts/myrm service ...` / `scripts/myrm doctor`

[OUTPUT]
- CLI process exit code (0 success, non-zero on operation failure or failed doctor items)

[POS]
Thin executable wrapper around `.cli.main` so the shell only resolves the interpreter and delegates.
"""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
