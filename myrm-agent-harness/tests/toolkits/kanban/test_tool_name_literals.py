"""The kanban tools' names are string literals in their ``@tool`` decorators, so counting those lines counts the tools.

[INPUT]
- myrm_agent_harness.toolkits.kanban._orchestrator_tools::build_orchestrator_tools (POS: the orchestrator's kanban tools)
- myrm_agent_harness.toolkits.kanban._worker_tools::build_worker_tools (POS: the worker's kanban tools)

[OUTPUT]
Fails when a kanban tool is built whose name no ``@tool("kanban_…")`` line in the toolkit spells out (a name kept behind a
constant), or when such a line names a tool that is not built.

[POS]
tests/toolkits/kanban/test_tool_name_literals.py; the product documentation states how many kanban tools each role has and
checks the number by counting those decorator lines, so a tool declared any other way drops out of the count with no
symptom at run time.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import MagicMock

from langchain_core.tools import BaseTool

from myrm_agent_harness.toolkits.kanban import _orchestrator_tools
from myrm_agent_harness.toolkits.kanban._orchestrator_tools import build_orchestrator_tools
from myrm_agent_harness.toolkits.kanban._worker_tools import build_worker_tools

_DECLARED_NAME = re.compile(r'^\s{4}@tool\("(kanban_\w+)"\)', re.MULTILINE)
_KANBAN_DIR = Path(_orchestrator_tools.__file__).parent


def _names(tools: Sequence[BaseTool]) -> frozenset[str]:
    return frozenset(tool.name for tool in tools)


def test_every_built_kanban_tool_is_declared_under_a_literal_name_and_no_other_is() -> None:
    declared = frozenset(
        name for path in _KANBAN_DIR.glob("*.py") for name in _DECLARED_NAME.findall(path.read_text(encoding="utf-8"))
    )
    built = _names(build_orchestrator_tools(MagicMock(), None)) | _names(build_worker_tools(MagicMock(), None))
    assert built == declared
