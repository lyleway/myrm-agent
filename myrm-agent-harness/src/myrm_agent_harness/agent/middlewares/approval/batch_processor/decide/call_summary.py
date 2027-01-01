"""[INPUT]
- myrm_agent_harness.agent.middlewares._session_context::get_active_resolved_tools (POS: the tool instances the current run publishes)
- myrm_agent_harness.utils.call_summary::CallSummary / CallSummaryDeclaration / call_summary_declaration (POS: the summary contract a tool declares)
- myrm_agent_harness.agent.middlewares.approval.batch_processor.decide.state::CallState (POS: one call's verdict and card context)

[OUTPUT]
- attach_call_summary: put a well-formed summary of a call that waits for a person into the call's card context

[POS]
A decision stage that runs just before ``review_before_asking``, so a call the security reviewer suggests refusing also gets
its summary. The summary is a lookup, so it runs under a time limit; a failed, slow or malformed summary is logged and dropped,
and the card goes out as it would without one. The call waits for a person either way.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Final

from myrm_agent_harness.agent.middlewares._session_context import get_active_resolved_tools
from myrm_agent_harness.utils.call_summary import CallSummary, CallSummaryDeclaration, call_summary_declaration

from .state import CallState

logger = logging.getLogger(__name__)

# A summary reads one record. A slower one would hold the approval card back, so the card goes out without it.
CALL_SUMMARY_TIMEOUT_SECONDS: Final = 2.0


async def attach_call_summary(call: CallState) -> None:
    """Put the call's summary into its card context, when the tool the run published declares one."""
    declaration = _declaration_of(call.tool_name)
    if declaration is None:
        return
    try:
        summary = await asyncio.wait_for(declaration.summarize(call.tool_input), CALL_SUMMARY_TIMEOUT_SECONDS)
    except TimeoutError:
        logger.warning(
            "[CALL_SUMMARY] %s summary took longer than %.1f s; the card goes out without it",
            call.tool_name,
            CALL_SUMMARY_TIMEOUT_SECONDS,
        )
        return
    except Exception:
        logger.warning("[CALL_SUMMARY] %s summary failed; the card goes out without it", call.tool_name, exc_info=True)
        return
    if summary is None:
        return
    if not _is_well_formed(summary):
        logger.warning("[CALL_SUMMARY] %s summary is not a non-empty en/zh pair; dropped", call.tool_name)
        return
    call.context()["call_summary"] = {"en": summary.en, "zh": summary.zh}


def _declaration_of(tool_name: str) -> CallSummaryDeclaration | None:
    for tool in get_active_resolved_tools() or ():
        if tool.name == tool_name:
            return call_summary_declaration(tool)
    return None


def _is_well_formed(summary: object) -> bool:
    # The fields are checked as text before any method runs: a declaration that returns a number must not raise here.
    if not isinstance(summary, CallSummary):
        return False
    return all(isinstance(text, str) and text.strip() for text in (summary.en, summary.zh))
