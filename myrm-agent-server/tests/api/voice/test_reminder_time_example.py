"""The ``set_reminder`` tool of both voice catalogs spells the time format it reads instead of naming a date.

A date written into an example is a future time the day it is written and a past one soon after, and a model copies it.
The two catalogs (OpenAI Realtime and Gemini Live) declare the same tool and must say the same thing.

[INPUT]
- app.api.voice.gemini_live::_build_gemini_tools (POS: the Gemini Live tool catalog)
- app.api.voice.tool_catalog::build_realtime_tools (POS: the Realtime tool catalog)

[OUTPUT]
- tests: the ``schedule_time`` description of ``set_reminder`` has no calendar date and shows the format, in each catalog

[POS]
Keeps the voice reminder's time example from going stale; the same rule for the cron tool is in the harness
``tests/support/cron_tool_claims.py``.
"""

from __future__ import annotations

import re

import pytest

from app.api.voice.gemini_live import _build_gemini_tools
from app.api.voice.tool_catalog import build_realtime_tools
from app.api.voice.voice_memory_context import VoiceMemoryContext

_MEMORY_OFF = VoiceMemoryContext(enable_memory=False, enable_wiki=False, enable_conversation_search=False)


def _schedule_time_description(catalog: str) -> str:
    tools = _build_gemini_tools((), _MEMORY_OFF) if catalog == "gemini" else build_realtime_tools((), _MEMORY_OFF)
    (reminder,) = [tool for tool in tools if tool.name == "set_reminder"]
    return str(reminder.parameters["properties"]["schedule_time"]["description"])


@pytest.mark.parametrize("catalog", ["gemini", "realtime"])
def test_the_time_example_names_no_calendar_date(catalog: str) -> None:
    description = _schedule_time_description(catalog)

    assert re.findall(r"\d{4}-\d{2}-\d{2}", description) == []
    assert "YYYY-MM-DDTHH:MM:SSZ" in description


def test_the_two_catalogs_describe_the_time_alike() -> None:
    assert _schedule_time_description("gemini") == _schedule_time_description("realtime")
