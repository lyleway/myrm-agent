"""The pure PTC script: which tools a script reaches and what it passes them.

[INPUT]
- .reader::extract_ptc_script, PtcScript, PtcCall, PTCArgumentValue, SkillExports (POS: static analysis of PTC scripts for the approval stage)
- .refusal::UNREADABLE_SCRIPT_REFUSAL (POS: what the model is told when a script that pays could not be read)
- .vocabulary::MAX_TOOL_CALL_SITES (POS: how many call sites of a script are read one by one)

[OUTPUT]
- extract_ptc_script, PtcScript, PtcCall, PTCArgumentValue, SkillExports, UNREADABLE_SCRIPT_REFUSAL, MAX_TOOL_CALL_SITES

[POS]
agent/security/ptc_script/__init__.py
Facade of the script reader. The approval stages read a script through it before it runs; the bash tool reads the same
script to tell its IPC server which tools the script may call.
"""

from __future__ import annotations

from .reader import PTCArgumentValue, PtcCall, PtcScript, SkillExports, extract_ptc_script
from .refusal import UNREADABLE_SCRIPT_REFUSAL
from .vocabulary import MAX_TOOL_CALL_SITES

__all__ = (
    "MAX_TOOL_CALL_SITES",
    "PTCArgumentValue",
    "PtcCall",
    "PtcScript",
    "SkillExports",
    "UNREADABLE_SCRIPT_REFUSAL",
    "extract_ptc_script",
)
