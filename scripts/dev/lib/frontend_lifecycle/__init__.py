"""Frontend restart admission: evidence-gated SIGTERM of the shared Vite dev server.

[INPUT]
  see gate.py / policy.py

[OUTPUT]
  python -m frontend_lifecycle admit|journal (CLI for dev-stack.sh)

[POS]
  Package facade; callers import submodules explicitly.
"""
