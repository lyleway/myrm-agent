"""Project skill directories of the agent hosts Myrm reads from.

[INPUT]
- (none)

[OUTPUT]
- WORKSPACE_SKILL_DIRS: tuple[str, ...] — repository-relative skill directories, one per host

[POS]
One list for two readers: the business layer loads these directories from a user's project, and the skill market
looks into them when it scans a third-party repository. Both therefore recognise the same host layouts.
"""

from __future__ import annotations

WORKSPACE_SKILL_DIRS: tuple[str, ...] = (
    ".myrm/skills",
    ".cursor/skills",
    ".claude/skills",
    ".agents/skills",
    ".codex/skills",
    ".hermes/skills",
)
