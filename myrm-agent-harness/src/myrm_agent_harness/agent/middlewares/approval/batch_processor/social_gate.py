"""Union gate for socially irreversible actions across the direct and the PTC path.

[INPUT]
- myrm_agent_harness.core.security.spend_governance::is_irreversible_social_action (POS: the predicate itself)
- myrm_agent_harness.core.security.tool_registry::resolve_safety_metadata (POS: the registered third-party-visible dimension)
- myrm_agent_harness.agent.middlewares.approval.script_reading::ScriptReading (POS: the tools a PTC script reaches)

[OUTPUT]
- social_irreversible: the one predicate the decision stages that hold a social send back (allowlist, allow gates,
  reviewer, card annotation) and the YOLO branch call; unions the call's own name with every tool the script reaches
  on the PTC path

[POS]
On the PTC path the visible tool name is the shell executor, so the predicate alone cannot see
the connector tools the script drives. ``CallState.script`` is read once when the call begins
and every stage judges the same tool set, so the union happens here without per-stage plumbing.
"""

from __future__ import annotations

from myrm_agent_harness.agent.middlewares.approval.script_reading import ScriptReading
from myrm_agent_harness.core.security.spend_governance import is_irreversible_social_action
from myrm_agent_harness.core.security.tool_registry import resolve_safety_metadata


def social_irreversible(
    script: ScriptReading | None,
    tool_name: str,
    tool_input: dict[str, object] | None,
) -> bool:
    """True when the call itself, or any tool its PTC script reaches, is socially irreversible."""
    if is_irreversible_social_action(tool_name, tool_input):
        return True
    if script is None:
        return False
    return any(resolve_safety_metadata(name).is_third_party_visible for name in script.tools)
