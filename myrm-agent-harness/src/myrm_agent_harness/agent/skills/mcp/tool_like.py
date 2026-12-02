"""What the script skill documents read from a tool.

[INPUT]
- (none)

[OUTPUT]
- ToolLike: a name and a description; ``args_schema`` and ``metadata`` are read when present

[POS]
The documents of a script skill (L1 catalog line, L2 function list, L3 function page) are built from the name,
description, input schema and output shape of each function. A LangChain tool from an MCP server and the endpoint
description of an OpenAPI service both answer this shape, so one generator documents both.
"""

from __future__ import annotations

from typing import Protocol


class ToolLike(Protocol):
    """A function a script can call, as far as its documents need to know."""

    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...
