"""The MCP path floor: what no MCP tool call may name as a path.

[INPUT]
- .floor::path_floor_refusal, Refusal, HUMAN_ONLY_MESSAGE, CALL_BUDGET, READING_COST (POS: the verdict on every path a call's parameters name)
- .candidates::MCP_EXTRA_PATH_KEYS (POS: the argument keys an MCP tool takes a path under beyond the file tools' own)

[OUTPUT]
- path_floor_refusal, Refusal, HUMAN_ONLY_MESSAGE, CALL_BUDGET, READING_COST, MCP_EXTRA_PATH_KEYS

[POS]
agent/security/path_floor/__init__.py
Facade of the path floor of MCP tool calls; the IPC proxy gates every request of a script through it, and the permission
engine gates the direct calls of the model's own MCP tools through it.
"""

from __future__ import annotations

from .candidates import MCP_EXTRA_PATH_KEYS
from .floor import CALL_BUDGET, HUMAN_ONLY_MESSAGE, READING_COST, Refusal, path_floor_refusal

__all__ = (
    "CALL_BUDGET",
    "HUMAN_ONLY_MESSAGE",
    "MCP_EXTRA_PATH_KEYS",
    "READING_COST",
    "Refusal",
    "path_floor_refusal",
)
