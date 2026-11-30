"""Canonical tool error categories for structured error classification.

Re-exports ``ToolErrorCategory`` from ``utils.errors``: a ``str`` enum, not a ``StrEnum``, because its members
are attached to results as they are. Its values are the frontend i18n keys (progressSteps.errorCategories.*).
A ``ToolError`` can still declare a plain string outside it (``version_conflict`` and ``masked_writeback`` in
``file_integrity_guard``), which the front end has no label for.

[INPUT]
- utils.errors::ToolErrorCategory (POS: Framework-level error handling. Defines ToolError (implementing format_for_llm protocol) and ModelOutputValidator for structured error reporting.)

[OUTPUT]
- ToolErrorCategory: Canonical error category for tool execution and guard errors.

[POS]
Canonical tool error categories for structured error classification.
"""

from __future__ import annotations

from myrm_agent_harness.utils.errors import ToolErrorCategory

__all__ = ["ToolErrorCategory"]
