"""Cross-tool conversation transcript parsing, remapping, and two-stage compaction.

[INPUT]
- .types::CanonicalTurnRole, CanonicalToolCall, CanonicalTranscriptTurn, TranscriptParseResult
- .path_remapper::SandboxPathRemapper, remap_path_string
- .tool_compactor::ToolOutputCompactor, compact_tool_output
- .claude_parser::ClaudeTranscriptParser
- .hermes_parser::HermesTranscriptParser

[OUTPUT]
- High-fidelity transcript parsers for Claude Code and Hermes.

[POS]
runtime/context/transcripts/__init__.py
Subsystem entrance for cross-assistant continuous conversation migration. The agents' own conversation lists
(``sessions``, ``session_sources``) are imported from their modules: they start the agents' processes, and a user of
the parsers alone should not pay for that.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.memory.strategies.clean_reducer import (
    CleanReductionResult,
    CleanTranscriptReducer,
    CleanTurn,
    clean_reduce_transcript,
)

from .claude_parser import ClaudeTranscriptParser
from .hermes_parser import HermesTranscriptParser
from .path_remapper import SandboxPathRemapper, remap_path_string
from .tool_compactor import ToolOutputCompactor, compact_tool_output
from .types import (
    CanonicalToolCall,
    CanonicalTranscriptTurn,
    CanonicalTurnRole,
    TranscriptParseResult,
)

__all__ = [
    "CanonicalTurnRole",
    "CanonicalToolCall",
    "CanonicalTranscriptTurn",
    "TranscriptParseResult",
    "SandboxPathRemapper",
    "remap_path_string",
    "ToolOutputCompactor",
    "compact_tool_output",
    "ClaudeTranscriptParser",
    "HermesTranscriptParser",
    "CleanTranscriptReducer",
    "CleanTurn",
    "CleanReductionResult",
    "clean_reduce_transcript",
]
