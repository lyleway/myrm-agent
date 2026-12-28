"""A tool call's one-line summary for the approval card a person answers.

[INPUT]
- langchain_core.tools::BaseTool (POS: the tool instance that carries the declaration)

[OUTPUT]
- CallSummary: the summary of one call, in English and Chinese
- CallSummaryDeclaration: how a tool instance summarizes one of its calls before a person is asked
- with_call_summary: attach a declaration to a tool instance; the copies the tool registry makes keep it
- call_summary_declaration: the declaration a tool instance carries, None when it carries none

[POS]
The contract between the approval stage that reads summaries and the toolkits that declare them. It lives in ``utils`` so a
toolkit can declare one without importing ``agent``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from langchain_core.tools import BaseTool

# Read back only through ``call_summary_declaration``, which checks the frozen type; the name alone proves nothing.
_ATTRIBUTE: Final = "call_summary_declaration"


@dataclass(frozen=True, slots=True)
class CallSummary:
    """One line in English and one in Chinese, both non-empty."""

    en: str
    zh: str


@dataclass(frozen=True, slots=True)
class CallSummaryDeclaration:
    """Writes the summary of one call from its arguments.

    ``summarize`` returns None when it has nothing to add. The approval stage runs it under a time limit: an error or a
    timeout leaves the card without a summary, and the call still waits for a person.
    """

    summarize: Callable[[dict[str, object]], Awaitable[CallSummary | None]]


def with_call_summary(tool: BaseTool, declaration: CallSummaryDeclaration) -> BaseTool:
    """Attach ``declaration`` to ``tool``.

    A pydantic tool rejects an unknown field, so the attribute is written past the model's field check, the way
    ``with_dynamic_hints`` writes its modifier.
    """
    try:
        setattr(tool, _ATTRIBUTE, declaration)
    except (ValueError, TypeError, AttributeError):
        object.__setattr__(tool, _ATTRIBUTE, declaration)
    return tool


def call_summary_declaration(tool: object) -> CallSummaryDeclaration | None:
    """The declaration ``tool`` carries, or None. A mock answers any attribute name, so the value must be the frozen type."""
    declaration = getattr(tool, _ATTRIBUTE, None)
    return declaration if isinstance(declaration, CallSummaryDeclaration) else None


__all__ = ["CallSummary", "CallSummaryDeclaration", "call_summary_declaration", "with_call_summary"]
