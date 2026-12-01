"""The argument descriptions of the browser tools only tell the model values it can pass."""

from __future__ import annotations

import re
from collections.abc import Iterator
from unittest.mock import MagicMock

from langchain_core.utils.function_calling import convert_to_openai_tool

from myrm_agent_harness.toolkits.browser.tools import create_browser_tools
from myrm_agent_harness.toolkits.browser.tools.snapshot import create_snapshot_tool

# A description that writes ``None`` as the value of "no limit" invites the model to send the string "None" to an integer
# field, which the schema rejects and the model pays for with another round trip; "no limit" is said by omitting the
# argument.
_NONE_AS_A_VALUE = re.compile(r"\bNone\b")


def _descriptions(schema: object, where: str = "") -> Iterator[tuple[str, str]]:
    """Every description in a tool's JSON schema, nested objects and array items included, with where it stands."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "description" and isinstance(value, str):
                yield where, value
            else:
                yield from _descriptions(value, f"{where}.{key}")
    elif isinstance(schema, list):
        for index, item in enumerate(schema):
            yield from _descriptions(item, f"{where}[{index}]")


def test_no_browser_tool_argument_offers_none_as_a_value() -> None:
    offenders = [
        f"{tool.name}{where}"
        for tool in create_browser_tools(MagicMock())
        for where, text in _descriptions(convert_to_openai_tool(tool)["function"]["parameters"])
        if _NONE_AS_A_VALUE.search(text)
    ]

    assert offenders == []


def test_the_snapshot_depth_limit_is_lifted_by_leaving_it_out() -> None:
    parameters = convert_to_openai_tool(create_snapshot_tool(MagicMock()))["function"]["parameters"]

    assert "omit" in parameters["properties"]["max_depth"]["description"].lower()
