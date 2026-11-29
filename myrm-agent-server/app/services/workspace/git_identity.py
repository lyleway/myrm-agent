"""The author this app gives a commit it makes in a repository that has none configured.

[INPUT]
- myrm_agent_harness.api.git_workspace::GitIdentity (POS: author name and email)

[OUTPUT]
- AGENT_IDENTITY: the fallback author of a commit or merge the app makes on the user's behalf

[POS]
Used only where the repository has no author of its own (the toolkit never overrides a configured one), so a kanban task's
auto-commit and a session worktree's commit read the same in ``git log``.
"""

from __future__ import annotations

from typing import Final

from myrm_agent_harness.api.git_workspace import GitIdentity

AGENT_IDENTITY: Final = GitIdentity(name="Myrm Agent", email="agent@myrm.local")
