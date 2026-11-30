"""Session worktree endpoints: a copy of the repository per chat, what it changed, and getting that delivered.

[INPUT]
- app.api.session_worktrees.lifecycle_routes::router (POS: list, isolate, diff, commit, remove)
- app.api.session_worktrees.delivery_routes::router (POS: push-target, push, pull-request; gated)
- app.api.session_worktrees.setup_routes::router (POS: how a new copy is prepared)

[OUTPUT]
- router: the endpoints under /session-worktrees

[POS]
``/chats/{chat_id}`` holds the chat's copies and ``/setup`` how new ones are prepared. The setup path is a literal next
to the chat prefix, so it is never read as a chat id.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.session_worktrees.delivery_routes import router as delivery_router
from app.api.session_worktrees.lifecycle_routes import router as lifecycle_router
from app.api.session_worktrees.setup_routes import router as setup_router

router = APIRouter()
router.include_router(setup_router, prefix="/setup")
router.include_router(lifecycle_router, prefix="/chats/{chat_id}")
router.include_router(delivery_router, prefix="/chats/{chat_id}/{worktree_id}")
