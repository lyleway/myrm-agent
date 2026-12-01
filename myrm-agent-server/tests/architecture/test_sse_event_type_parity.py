"""Every SSE frame type the server emits must be one the frontend accepts.

The frontend drops a frame whose ``type`` is not in its manifest (and warns in the browser console), so a type
added on either side without the other is a silent loss. Two sources are checked: the harness ``AgentEventType``
enum, and the frames the server's stream layer builds itself as dict literals.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

from myrm_agent_harness.core.events.types import AgentEventType

_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "frontend_sse_event_types.json"
_STREAM_LAYER = Path(__file__).resolve().parents[2] / "app" / "services" / "agent"
# Dict literals with a constant ``type`` that are not stream frames: LLM content blocks and goal-draft kinds.
_NON_FRAME_SUBTREES = frozenset({"goals", "params"})

# Harness value -> frontend canonical type (see knownSseEventTypes.ts)
_TYPE_ALIASES: dict[str, str] = {
    AgentEventType.CANCELLED.value: "agent_cancelled",
}

_REGENERATE_HINT = "Regenerate via: cd myrm-agent-frontend && bun run scripts/export-known-sse-event-types.ts"


def _frontend_types() -> set[str]:
    return set(json.loads(_FIXTURE.read_text(encoding="utf-8")))


def _server_frame_types() -> set[str]:
    """The constant ``type`` values of every dict literal the stream layer builds."""
    types: set[str] = set()
    for path in _STREAM_LAYER.rglob("*.py"):
        if _NON_FRAME_SUBTREES & set(path.relative_to(_STREAM_LAYER).parts[:-1]):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Dict):
                continue
            for key, value in zip(node.keys, node.values, strict=True):
                if (
                    isinstance(key, ast.Constant)
                    and key.value == "type"
                    and isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                ):
                    types.add(value.value)
    return types


def test_harness_agent_event_types_covered_by_frontend_manifest() -> None:
    frontend_types = _frontend_types()
    harness_types = {member.value for member in AgentEventType}

    missing: set[str] = set()
    for harness_value in harness_types:
        if harness_value in frontend_types:
            continue
        alias = _TYPE_ALIASES.get(harness_value)
        if alias is not None and alias in frontend_types:
            continue
        missing.add(harness_value)

    assert not missing, f"Harness AgentEventType values missing from frontend SSE manifest: {sorted(missing)}. {_REGENERATE_HINT}"


def test_server_stream_frames_covered_by_frontend_manifest() -> None:
    server_types = _server_frame_types()

    assert server_types, "the scan found no stream frames: the stream layer moved or the scan is broken"
    missing = server_types - _frontend_types()
    assert not missing, (
        f"Stream-layer frame types the frontend would drop: {sorted(missing)}. Register each in the frontend "
        f"AgentEventType and its event union, or exclude a dict that is not a frame. {_REGENERATE_HINT}"
    )
