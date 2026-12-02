"""[INPUT]
- ..reference_warnings::ContextReferenceWarning (POS: user-facing notice of a turn's @ references)

[OUTPUT]
- MentionContext: per-turn accumulation state shared by the pipeline and every reference handler
  (resolved workspace, agent id, whether the agent can fetch web pages, emitted fragments, bytes consumed so far,
  warnings, ids of the stored files whose content the block could not carry)

[POS]
The mutable state of one @-mention expansion. Handlers append fragments, add their byte cost and judge it
against the shared per-file and total limits (`xml._can_inline`); the pipeline reads the result for its
token-budget warnings.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..reference_warnings import ContextReferenceWarning


@dataclass(slots=True)
class MentionContext:
    workspace_real: str
    agent_id: str | None = None
    web_fetch_enabled: bool = True
    parts: list[str] = field(default_factory=list)
    total_bytes: int = 0
    warnings: list[ContextReferenceWarning] = field(default_factory=list)
    # A stored file has no path the model could read until it is copied into the workspace; the enrichment stage copies these.
    unread_stored_file_ids: list[str] = field(default_factory=list)
